"""What fans and staff call. Joining is not here: it goes straight into a queue."""
import base64
import hashlib
import hmac
import json
import logging
import os
import re

import boto3

import store

log = logging.getLogger()
log.setLevel(logging.INFO)
SECRET = re.compile(r"[0-9a-f]{64}")
HOLD_ID = re.compile(r"[0-9a-f]{32}")
TICKET = re.compile(r"[0-9]{3}\.[0-9a-f]{32}")
_clients = {}
_staff_key = None


def client(name):
    if name not in _clients:
        _clients[name] = boto3.client(name)
    return _clients[name]


def reply(status, data):
    return {"statusCode": status, "body": json.dumps(data, default=int),
            "headers": {"content-type": "application/json", "cache-control": "no-store"}}


class BadRequest(Exception):
    pass


def handler(event, context):
    try:
        return reply(200, ROUTES[event["routeKey"]](event))
    except BadRequest as e:
        return reply(400, {"error": str(e)})
    except PermissionError:
        return reply(401, {"error": "not_allowed"})
    except store.Refused as e:
        return reply(409, {"error": str(e)})
    except store.Busy:
        return reply(503, {"error": "busy"})


def body(event):
    raw = event.get("body") or "{}"
    try:
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw)
        data = json.loads(raw)
    except ValueError:
        raise BadRequest("bad_json") from None
    if not isinstance(data, dict):
        raise BadRequest("bad_json")
    return data


def field(data, name, pattern):
    value = data.get(name)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise BadRequest(f"bad_{name}")
    return value


def who(event):
    """The browser keeps a secret. Its fingerprint is the public fan ID."""
    secret = event["headers"].get("x-fan-secret", "")
    if not SECRET.fullmatch(secret):
        raise PermissionError
    return hashlib.sha256(secret.encode()).hexdigest()


def staff_only(event):
    global _staff_key
    if _staff_key is None:
        _staff_key = client("ssm").get_parameter(
            Name=os.environ["STAFF_KEY_PARAMETER"], WithDecryption=True)["Parameter"]["Value"]
    if not hmac.compare_digest(event["headers"].get("x-staff-key", "").encode(),
                               _staff_key.encode()):
        raise PermissionError


def me(event):
    fan_id = who(event)
    fan = store.fan(fan_id)
    if not fan:
        return {"state": "joining"}   # still in the join queue, or never joined
    if "number" not in fan and store.drop()["state"] == "selling":
        store.give_missing_numbers([fan_id])
        fan = store.fan(fan_id)
    state = store.effective_state(fan, store.now())
    show = {"in": ["turn_until"], "holding": ["hold_id", "seat", "hold_until"],
            "bought": ["seat", "ticket"]}.get(state, [])
    return {"state": state, "number": fan.get("number"), "now": store.now(),
            **{k: fan[k] for k in show}}


def hold(event):
    fan_id = who(event)
    held, is_new = store.hold(fan_id)
    if is_new:
        try:
            client("sqs").send_message(
                QueueUrl=os.environ["RELEASE_QUEUE"], DelaySeconds=store.HOLD_SECONDS + 1,
                MessageBody=json.dumps({"seat": held["seat"], "hold_id": held["hold_id"],
                                        "fan": fan_id}))
        except Exception:
            # Only a tidy-up timer. The seat's own expiry time still frees it.
            log.exception("could not set the release timer")
    return {**held, "now": store.now()}


def pay(event):
    fan_id, data = who(event), body(event)
    if data.get("test_result") not in ("approve", "decline"):
        raise BadRequest("bad_test_result")
    order = store.pay(fan_id, field(data, "hold_id", HOLD_ID),
                      data["test_result"] == "approve")
    return {k: order[k] for k in ("state", "seat", "ticket", "hold_until") if k in order}


def requeue(event):
    fan_id = who(event)
    store.requeue(fan_id)
    return me(event)


def check_in(event):
    staff_only(event)
    return store.check_in(field(body(event), "code", TICKET))


def stats(event):
    staff_only(event)
    t, seats = store.now(), store.seats()
    failed = 0
    for url in (os.environ["JOIN_DLQ"], os.environ["RELEASE_DLQ"]):
        failed += int(client("sqs").get_queue_attributes(
            QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"]
        )["Attributes"]["ApproximateNumberOfMessages"])
    free = sum(1 for s in seats if store.is_available(s, t))
    sold = sum(1 for s in seats if s["state"] == "sold")
    serving, tail = store.get("GATE", "GATE")["serving"], store.get("QUEUE", "QUEUE")["tail"]
    return {"state": store.drop()["state"], "sold": sold, "free": free,
            "held": len(seats) - sold - free, "queue": tail, "serving": serving,
            "waiting": tail - serving, "failed_messages": failed, "now": t}


ROUTES = {"GET /me": me, "POST /hold": hold, "POST /pay": pay, "POST /requeue": requeue,
          "POST /checkin": check_in, "GET /stats": stats}
