"""Runs the sale. Step Functions calls this with one action at a time."""
import json
import os
import time

import boto3

import draw
import store

LET_IN_PER_TICK = int(os.environ.get("LET_IN_PER_TICK", "50"))
_clients = {}


def client(name):
    if name not in _clients:
        _clients[name] = boto3.client(name)
    return _clients[name]


def secret_seed():
    return client("ssm").get_parameter(
        Name=os.environ["SEED_PARAMETER"], WithDecryption=True)["Parameter"]["Value"]


def publish(name, data):
    client("s3").put_object(
        Bucket=os.environ["STATUS_BUCKET"], Key=name, Body=json.dumps(data, default=int),
        ContentType="application/json", CacheControl="max-age=2")


def publish_status(drop, serving=0, tail=0, seats_left=None):
    publish("status.json", {
        "state": drop["state"], "sale_at": drop["sale_at"], "ends_at": drop["ends_at"],
        "serving": serving, "queue": tail,
        "seats_left": drop["seats"] if seats_left is None else seats_left,
        "seed_hash": drop["seed_hash"], "updated_at": store.now()})


def handler(event, context):
    return {"open": open_doors, "freeze": freeze, "draw": run_draw,
            "tick": tick, "erase": erase}[event["action"]](event)


def open_doors(event):
    sale_at, ends_at = int(event["sale_at"]), int(event["ends_at"])
    if not 0 < ends_at - sale_at <= 7200:   # Step Functions stops after 25,000 events
        raise ValueError("the sale must last between 1 second and 2 hours")
    store.open_drop(int(os.environ.get("SEATS", "500")), sale_at, ends_at,
                    draw.fingerprint(secret_seed()))
    drop = store.drop()
    if (drop["sale_at"], drop["ends_at"]) != (sale_at, ends_at):
        raise ValueError("this table already holds a different drop; deploy a fresh one")
    publish_status(drop)
    # Step Functions waits until a written-out time, not a number of seconds.
    return {"sale_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(sale_at))}


def freeze(event):
    """Stop adding fans to the draw. The clock then waits longer than a join
    worker can live, so no half-finished join can change the list."""
    store.move_drop("open", "drawing")
    publish_status(store.drop())


def run_draw(event):
    """Early fans in random order, then the others by arrival time."""
    drop = store.drop()
    if drop["state"] != "drawing":
        return   # a retry after success
    seed = secret_seed()
    if draw.fingerprint(seed) != drop["seed_hash"]:
        raise ValueError("the seed is not the one we promised")
    fans = store.everyone()
    early = [f["fan"] for f in fans if f["early"]]
    late = sorted((f for f in fans if not f["early"]),
                  key=lambda f: (f["joined_at"], f["fan"]))
    ordered = draw.order(seed, early)
    store.save_draw(fans, ordered + [f["fan"] for f in late])
    publish("draw.json", {"seed": seed, "seed_hash": drop["seed_hash"], "order": ordered})
    store.move_drop("drawing", "selling")


def tick(event):
    drop = store.drop()
    serving, left, sold = store.let_in(LET_IN_PER_TICK)
    if drop["state"] == "selling" and (sold == drop["seats"] or store.now() >= drop["ends_at"]):
        store.move_drop("selling", "closed")
        drop = store.drop()
    publish_status(drop, serving, int(store.get("QUEUE", "QUEUE")["tail"]), left)
    return {"done": drop["state"] == "closed"}


def erase(event):
    """Clear a finished sale so the same table can hold the next one. Only an
    administrator can ask for this; the clock and the website never do."""
    drop = store.drop()
    if drop and drop["state"] == "selling" and store.now() < drop["ends_at"]:
        raise ValueError("this sale has not ended yet")
    store.erase_everything()
