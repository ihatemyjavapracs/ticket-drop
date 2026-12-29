"""Every rule that protects a seat lives in this file.

One DynamoDB table, keyed by pk + sk:

  DROP          DROP        state: open -> drawing -> selling -> closed
  QUEUE         QUEUE       tail: the last queue number given out
  GATE          GATE        serving: the last queue number let in
  FAN#<id>      FAN         one fan: number, state, hold or ticket
  PLACE#<block> <number>    queue number -> fan id
  INSIDE        <fan id>    let in, but has not taken a seat yet
  SEAT          001..500    one record per seat: free, held or sold
  ORDER#<hold>  ORDER       at most one order per hold: paid or refunded
  TICKET#<seat> TICKET      at most one ticket per seat

Fan states: waiting -> in -> holding -> bought, or lapsed after a missed turn.
Times are whole seconds. An expired hold counts as free wherever we look at it,
so no timer has to fire for a seat to go back on sale.
"""
import os
import random
import secrets
import time

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.config import Config
from botocore.exceptions import ClientError

HOLD_SECONDS = int(os.environ.get("HOLD_SECONDS", "300"))
TURN_SECONDS = int(os.environ.get("TURN_SECONDS", "120"))
PLACES_PER_BLOCK = 1000   # spreads queue numbers over many partitions
FANS_PER_WRITE = 45       # DynamoDB allows 100 changes per transaction

_db = None
_out = TypeSerializer().serialize
_in = TypeDeserializer().deserialize


class Refused(Exception):
    """A rule said no. The message is a short code the website can show."""


class Busy(Exception):
    """Too much contention right now. Safe to try again."""


# ---------- small DynamoDB helpers ----------

def db():
    global _db
    if _db is None:
        _db = boto3.client("dynamodb", config=Config(
            retries={"mode": "standard", "total_max_attempts": 4},
            connect_timeout=2, read_timeout=5, max_pool_connections=50))
    return _db


def table():
    return os.environ["TABLE"]


def now():
    return int(time.time())


def pack(item):
    return {k: _out(v) for k, v in item.items()}


def unpack(item):
    return {k: _in(v) for k, v in item.items()} if item else None


def key(pk, sk):
    return pack({"pk": pk, "sk": sk})


def get(pk, sk):
    return unpack(db().get_item(TableName=table(), Key=key(pk, sk),
                                ConsistentRead=True).get("Item"))


def query(pk, first=None, last=None):
    names, values = {"#pk": "pk"}, {":pk": pk}
    condition = "#pk = :pk"
    if first is not None:
        names["#sk"] = "sk"
        values.update({":first": first, ":last": last})
        condition += " AND #sk BETWEEN :first AND :last"
    pages = db().get_paginator("query").paginate(
        TableName=table(), KeyConditionExpression=condition, ConsistentRead=True,
        ExpressionAttributeNames=names, ExpressionAttributeValues=pack(values))
    return [unpack(i) for page in pages for i in page["Items"]]


def put_new(item):
    return {"Put": {"TableName": table(), "Item": pack(item),
                    "ConditionExpression": "attribute_not_exists(pk)"}}


def update(pk, sk, change, condition, names=None, **values):
    action = {"TableName": table(), "Key": key(pk, sk), "UpdateExpression": change,
              "ConditionExpression": condition,
              "ExpressionAttributeValues": pack({f":{k}": v for k, v in values.items()})}
    if names:
        action["ExpressionAttributeNames"] = names
    return {"Update": action}


def delete(pk, sk):
    return {"Delete": {"TableName": table(), "Key": key(pk, sk)}}


def all_or_nothing(actions):
    """Run one transaction. True if everything happened, False if a condition
    failed and so nothing happened. Pure contention is retried."""
    for attempt in range(8):
        try:
            db().transact_write_items(TransactItems=actions)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            codes = {r.get("Code") for r in e.response.get("CancellationReasons", [])}
            if "ConditionalCheckFailed" in codes:
                return False
            if not codes & {"TransactionConflict", "ThrottlingError",
                            "ProvisionedThroughputExceeded"}:
                raise
            time.sleep(random.uniform(0, 0.02 * 2 ** attempt))
    raise Busy("contention")


def one(action):
    """Run a single conditional change. True if it happened."""
    for attempt in range(8):
        try:
            if "Update" in action:
                db().update_item(**action["Update"])
            else:
                db().delete_item(**action["Delete"])
            return True
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code == "ConditionalCheckFailedException":
                return False
            if code != "TransactionConflictException":
                raise
            time.sleep(random.uniform(0, 0.02 * 2 ** attempt))
    raise Busy("contention")


# ---------- setting up a drop ----------

def seat_name(n):
    return f"{n:03d}"


def open_drop(seats, sale_at, ends_at, seed_hash):
    """Create the drop and its seats. Running it twice changes nothing."""
    first = [put_new({"pk": "QUEUE", "sk": "QUEUE", "tail": 0}),
             put_new({"pk": "GATE", "sk": "GATE", "serving": 0})]
    all_or_nothing(first)
    for start in range(1, seats + 1, 100):
        batch = range(start, min(start + 100, seats + 1))
        all_or_nothing([put_new({"pk": "SEAT", "sk": seat_name(n), "state": "free"})
                        for n in batch])
    # Written last: when the drop exists, everything it needs exists too.
    all_or_nothing([put_new({"pk": "DROP", "sk": "DROP", "state": "open", "seats": seats,
                             "sale_at": sale_at, "ends_at": ends_at,
                             "seed_hash": seed_hash})])


def erase_everything():
    """The DROP record goes last, so a half-finished erase can simply be run again."""
    pages = db().get_paginator("scan").paginate(
        TableName=table(), ConsistentRead=True, ProjectionExpression="pk, sk")
    keys = [i for page in pages for i in page["Items"] if i["pk"]["S"] != "DROP"]
    for k in keys + [key("DROP", "DROP")]:
        db().delete_item(TableName=table(), Key=k)


def drop():
    return get("DROP", "DROP")


def move_drop(old, new):
    return one(update("DROP", "DROP", "SET #s = :new", "#s = :old",
                      {"#s": "state"}, new=new, old=old))


# ---------- joining and queue numbers ----------

def fan(fan_id):
    return get(f"FAN#{fan_id}", "FAN")


def place_key(number):
    return f"PLACE#{number // PLACES_PER_BLOCK}", f"{number:09d}"


def new_place(number, fan_id):
    pk, sk = place_key(number)
    return put_new({"pk": pk, "sk": sk, "fan": fan_id})


def join_unnumbered(fan_id, joined_at, early):
    """Before the sale: remember the fan. The draw gives the number later."""
    return all_or_nothing([put_new({
        "pk": f"FAN#{fan_id}", "sk": "FAN", "fan": fan_id, "state": "waiting",
        "joined_at": joined_at, "early": early})])


def _set_number(fan_id, number):
    return update(f"FAN#{fan_id}", "FAN", "SET #n = :n",
                  "attribute_exists(pk) AND attribute_not_exists(#n)",
                  {"#n": "number"}, n=number)


def _take_numbers(actions_for, fan_ids):
    """Give the next numbers to these fans in one transaction, so a crash can
    never leave a gap in the queue or a fan with two numbers."""
    tail = int(get("QUEUE", "QUEUE")["tail"])
    actions = [update("QUEUE", "QUEUE", "SET tail = :new", "tail = :old",
                      new=tail + len(fan_ids), old=tail)]
    for number, fan_id in enumerate(fan_ids, tail + 1):
        actions += [actions_for(fan_id, number), new_place(number, fan_id)]
    return all_or_nothing(actions)


def _number_until_done(fan_ids, still_needs, actions_for):
    for attempt in range(12):
        todo = [f for f in fan_ids if still_needs(fan(f))]
        if not todo or _take_numbers(actions_for, todo[:FANS_PER_WRITE]):
            if len(todo) <= FANS_PER_WRITE:
                return
            continue
        time.sleep(random.uniform(0, 0.01 * 2 ** min(attempt, 6)))
    raise Busy("queue numbers")


def join_numbered(joins):
    """After the draw: new fans go straight to the back. joins = {fan_id: joined_at}."""
    def add(fan_id, number):
        return put_new({"pk": f"FAN#{fan_id}", "sk": "FAN", "fan": fan_id,
                        "state": "waiting", "joined_at": joins[fan_id],
                        "early": False, "number": number})
    _number_until_done(list(joins), lambda f: f is None, add)


def give_missing_numbers(fan_ids):
    """For fans saved without a number once the sale is running."""
    _number_until_done(list(fan_ids), lambda f: f and "number" not in f, _set_number)


def requeue(fan_id):
    """A fan who missed their turn may go to the back of the queue."""
    t = now()

    def add(fan_id, number):
        # A hold or a turn that ran out is only "lapsed" once somebody tidies it,
        # so accept the untidied versions too.
        return update(f"FAN#{fan_id}", "FAN",
                      "SET #n = :n, #s = :waiting REMOVE hold_id, hold_until, seat, turn_until",
                      "#s = :lapsed OR (#s = :in AND turn_until <= :t) "
                      "OR (#s = :holding AND hold_until <= :t)",
                      {"#n": "number", "#s": "state"}, n=number, t=t, waiting="waiting",
                      lapsed="lapsed", holding="holding", **{"in": "in"})
    _number_until_done([fan_id], lambda f: f and effective_state(f, t) == "lapsed", add)
    delete_if_stale(fan_id, t)


def effective_state(f, t):
    if f["state"] == "in" and f["turn_until"] <= t:
        return "lapsed"
    if f["state"] == "holding" and f["hold_until"] <= t:
        return "lapsed"
    return f["state"]


def everyone():
    pages = db().get_paginator("scan").paginate(
        TableName=table(), ConsistentRead=True, FilterExpression="sk = :fan",
        ExpressionAttributeValues=pack({":fan": "FAN"}))
    return [unpack(i) for page in pages for i in page["Items"]]


def save_draw(fans, ordered):
    """Write the drawn order. After a crash, run it again: fans who already have a
    number keep it and the rest continue from there."""
    numbered = {f["fan"] for f in fans if "number" in f}
    todo = [fan_id for fan_id in ordered if fan_id not in numbered]
    for start in range(0, len(todo), FANS_PER_WRITE):
        batch = todo[start:start + FANS_PER_WRITE]
        first = len(numbered) + start
        actions = [update("QUEUE", "QUEUE", "SET tail = :new", "tail = :old",
                          new=first + len(batch), old=first)]
        for number, fan_id in enumerate(batch, first + 1):
            actions += [_set_number(fan_id, number), new_place(number, fan_id)]
        if not all_or_nothing(actions):
            raise Busy("another draw is running")


# ---------- the gate ----------

def seats():
    return query("SEAT")


def is_available(seat, t):
    return seat["state"] == "free" or (seat["state"] == "held" and seat["hold_until"] <= t)


def delete_if_stale(fan_id, t):
    action = delete("INSIDE", fan_id)
    action["Delete"].update(ConditionExpression="turn_until <= :t",
                            ExpressionAttributeValues=pack({":t": t}))
    one(action)


def end_missed_turns(inside, t):
    for person in inside:
        if person["turn_until"] <= t:
            one(update(f"FAN#{person['sk']}", "FAN", "SET #s = :lapsed",
                       "#s = :in AND turn_until <= :t", {"#s": "state"},
                       lapsed="lapsed", t=t, **{"in": "in"}))
            delete_if_stale(person["sk"], t)


def let_in(limit):
    """Let the next fans in, but never more than there are seats for them.
    Returns (serving, seats left to sell, sold)."""
    t = now()
    # Order matters. A fan moving from "inside" to "holding" between these two
    # reads is counted twice, which lets in too few, never too many.
    inside = query("INSIDE")
    all_seats = seats()
    end_missed_turns(inside, t)
    waiting_inside = sum(1 for p in inside if p["turn_until"] > t)
    available = sum(1 for s in all_seats if is_available(s, t))
    sold = sum(1 for s in all_seats if s["state"] == "sold")
    serving = int(get("GATE", "GATE")["serving"])
    tail = int(get("QUEUE", "QUEUE")["tail"])
    room = min(limit, available - waiting_inside, tail - serving)
    while room > 0:
        numbers = range(serving + 1, serving + 1 + min(room, 30))
        fans = _fans_at(numbers)
        actions = [update("GATE", "GATE", "SET serving = :new", "serving = :old",
                          new=numbers[-1], old=serving)]
        for fan_id in fans:
            actions += [update(f"FAN#{fan_id}", "FAN", "SET #s = :in, turn_until = :until",
                               "#s = :waiting", {"#s": "state"}, waiting="waiting",
                               until=t + TURN_SECONDS, **{"in": "in"}),
                        {"Put": {"TableName": table(), "Item": pack({
                            "pk": "INSIDE", "sk": fan_id, "turn_until": t + TURN_SECONDS})}}]
        if not all_or_nothing(actions):
            break   # another gate got there first; the next tick carries on
        serving = numbers[-1]
        room -= len(numbers)
    return serving, available, sold


def _fans_at(numbers):
    found = {}
    for block in sorted({n // PLACES_PER_BLOCK for n in numbers}):
        for p in query(f"PLACE#{block}", f"{numbers[0]:09d}", f"{numbers[-1]:09d}"):
            found[p["sk"]] = p["fan"]
    return [found[f"{n:09d}"] for n in numbers]


# ---------- buying ----------

def hold(fan_id):
    """Hold one seat for this fan. Returns (hold, is_new). Clicking twice gives the same hold."""
    for _ in range(25):
        t = now()
        me = fan(fan_id)
        if not me:
            raise Refused("not_joined")
        state = effective_state(me, t)
        if state == "holding":
            return {k: me[k] for k in ("hold_id", "seat", "hold_until")}, False
        if state != "in":
            raise Refused({"waiting": "not_your_turn", "bought": "already_bought"}
                          .get(state, "turn_missed"))
        free = [s for s in seats() if is_available(s, t)]
        if not free:
            raise Refused("sold_out")
        seat = random.choice(free)["sk"]   # random, so buyers rarely collide
        hold_id, until = secrets.token_hex(16), t + HOLD_SECONDS
        if all_or_nothing([
            update("SEAT", seat,
                   "SET #s = :held, hold_id = :hold, hold_until = :until, fan = :fan",
                   "#s = :free OR (#s = :held AND hold_until <= :t)", {"#s": "state"},
                   held="held", free="free", hold=hold_id, until=until, fan=fan_id, t=t),
            update(f"FAN#{fan_id}", "FAN",
                   "SET #s = :holding, hold_id = :hold, hold_until = :until, seat = :seat",
                   "#s = :in AND turn_until > :t", {"#s": "state"},
                   holding="holding", hold=hold_id, until=until, seat=seat, t=t,
                   **{"in": "in"}),
            delete("INSIDE", fan_id),
        ]):
            return {"hold_id": hold_id, "seat": seat, "hold_until": until}, True
        # Someone took that seat, or this fan clicked twice. Look again.
    raise Busy("seats")


def pay(fan_id, hold_id, approve):
    """Finish a test payment. Returns the order. Paying twice gives the same order."""
    for _ in range(5):
        order = get(f"ORDER#{hold_id}", "ORDER")
        if order:
            if order["fan"] != fan_id:
                raise Refused("unknown_hold")
            return order
        me = fan(fan_id)
        if not me or me.get("hold_id") != hold_id:
            raise Refused("unknown_hold")
        if not approve:
            if me["hold_until"] <= now():
                raise Refused("hold_expired")
            return {"state": "declined", "seat": me["seat"], "hold_until": me["hold_until"]}
        t = now()
        seat = me["seat"]
        order = {"pk": f"ORDER#{hold_id}", "sk": "ORDER", "fan": fan_id, "seat": seat, "at": t}
        if me["hold_until"] <= t:
            # The money arrived too late. Never sell; record a (simulated) refund.
            order["state"] = "refunded"
            if all_or_nothing([put_new(order)]):
                return order
            continue
        order.update(state="paid", ticket=f"{seat}.{secrets.token_hex(16)}")
        if all_or_nothing([
            update("SEAT", seat, "SET #s = :sold",
                   "#s = :held AND hold_id = :hold AND hold_until > :t", {"#s": "state"},
                   sold="sold", held="held", hold=hold_id, t=t),
            put_new(order),
            put_new({"pk": f"TICKET#{seat}", "sk": "TICKET", "code": order["ticket"],
                     "fan": fan_id, "issued_at": t}),
            update(f"FAN#{fan_id}", "FAN", "SET #s = :bought, ticket = :ticket",
                   "#s = :holding AND hold_id = :hold", {"#s": "state"},
                   bought="bought", holding="holding", ticket=order["ticket"], hold=hold_id),
        ]):
            return order
        # A double click won the race, or the hold just ran out. Look again.
    raise Busy("payment")


def release(seat, hold_id, fan_id):
    """Tidy up after an unpaid hold. An old timer can never free someone else's seat."""
    t = now()
    freed = one(update("SEAT", seat, "SET #s = :free REMOVE hold_id, hold_until, fan",
                       "#s = :held AND hold_id = :hold AND hold_until <= :t",
                       {"#s": "state"}, free="free", held="held", hold=hold_id, t=t))
    one(update(f"FAN#{fan_id}", "FAN", "SET #s = :lapsed",
               "#s = :holding AND hold_id = :hold AND hold_until <= :t",
               {"#s": "state"}, lapsed="lapsed", holding="holding", hold=hold_id, t=t))
    return freed


def check_in(code):
    """Let a ticket in once. Returns the time it was first used if it is a repeat."""
    seat = code.split(".")[0]
    t = now()
    if one(update(f"TICKET#{seat}", "TICKET", "SET checked_in_at = :t",
                  "code = :code AND attribute_not_exists(checked_in_at)", t=t, code=code)):
        return {"result": "ok", "seat": seat, "at": t}
    ticket = get(f"TICKET#{seat}", "TICKET")
    if not ticket or ticket["code"] != code:
        return {"result": "invalid"}
    return {"result": "already_used", "seat": seat, "at": ticket["checked_in_at"]}
