import hashlib
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest

import api
import draw
import gate
import local
import store
import worker


def fan_id(n):
    return hashlib.sha256(secret(n).encode()).hexdigest()


def secret(n):
    return hashlib.sha256(f"fan {n}".encode()).hexdigest()


def everyone(kind):
    return [i for i in scan() if i["sk"] == kind]


def scan():
    pages = store.db().get_paginator("scan").paginate(TableName=store.table())
    return [store.unpack(i) for p in pages for i in p["Items"]]


def together(jobs):
    """Run jobs at the same moment. Returns results; refusals come back as text."""
    def safe(job):
        try:
            return job()
        except store.Refused as e:
            return str(e)
    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(safe, jobs))


def join(numbers, at):
    numbers = list(numbers)
    for i in range(0, len(numbers), 10):
        worker.join_handler(local.sqs_event(
            [json.dumps({"fan": fan_id(n)}) for n in numbers[i:i + 10]], at), None)


@pytest.fixture
def sale(table, clock, monkeypatch):
    """A running sale: sale(seats, fans) with every fan drawn a number."""
    def start(seats, fans, let_in=True):
        monkeypatch.setenv("SEATS", str(seats))
        t = clock()
        gate.handler({"action": "open", "sale_at": t + 60, "ends_at": t + 7000}, None)
        join(range(fans), t)
        clock.skip(60)
        gate.handler({"action": "freeze"}, None)
        gate.handler({"action": "draw"}, None)
        if let_in:
            gate.handler({"action": "tick"}, None)
    return start


def call(route, n=None, body=None, staff=None):
    headers = {}
    if n is not None:
        headers["x-fan-secret"] = secret(n)
    if staff:
        headers["x-staff-key"] = staff
    r = api.handler({"routeKey": route, "headers": headers,
                     "body": json.dumps(body) if body is not None else None}, None)
    return r["statusCode"], json.loads(r["body"])


def buy(n):
    h = store.hold(fan_id(n))[0]
    return store.pay(fan_id(n), h["hold_id"], True)


# ---------- the last seat ----------

@pytest.mark.parametrize("round", range(5))
def test_many_buyers_want_the_last_seat(sale, round):
    sale(seats=1, fans=12)
    # The gate would admit only one fan. Force all 12 in, to test the seat rule itself.
    until = store.now() + 100
    for n in range(12):
        store.one(store.update(f"FAN#{fan_id(n)}", "FAN", "SET #s = :s, turn_until = :u",
                               "attribute_exists(pk)", {"#s": "state"}, s="in", u=until))
    results = together([lambda n=n: buy(n) for n in range(12)])
    winners = [r for r in results if isinstance(r, dict)]
    assert len(winners) == 1 and winners[0]["state"] == "paid"
    assert set(r for r in results if isinstance(r, str)) == {"sold_out"}
    assert len(everyone("TICKET")) == 1


def test_gate_never_lets_in_more_fans_than_seats(sale):
    sale(seats=3, fans=20)
    assert Counter(f["state"] for f in everyone("FAN")) == {"in": 3, "waiting": 17}
    for _ in range(3):
        gate.handler({"action": "tick"}, None)
    assert local.read_public("status.json")["serving"] == 3


def test_two_gates_at_once_do_not_overfill(sale):
    sale(seats=5, fans=40, let_in=False)
    together([lambda: store.let_in(50)] * 4)
    assert Counter(f["state"] for f in everyone("FAN"))["in"] == 5


# ---------- duplicate clicks ----------

def test_double_click_on_hold_gives_one_seat(sale):
    sale(seats=10, fans=1)
    holds = together([lambda: store.hold(fan_id(0))] * 8)
    assert len({h["hold_id"] for h, _ in holds}) == 1
    assert sum(new for _, new in holds) == 1
    assert Counter(s["state"] for s in store.seats()) == {"held": 1, "free": 9}


def test_double_click_on_pay_gives_one_ticket(sale):
    sale(seats=10, fans=1)
    h = store.hold(fan_id(0))[0]
    orders = together([lambda: store.pay(fan_id(0), h["hold_id"], True)] * 8)
    assert len({o["ticket"] for o in orders}) == 1
    assert len(everyone("TICKET")) == 1 and len(everyone("ORDER")) == 1


def test_a_fan_cannot_buy_twice(sale):
    sale(seats=10, fans=1)
    buy(0)
    with pytest.raises(store.Refused, match="already_bought"):
        store.hold(fan_id(0))


def test_same_join_delivered_twice(sale, clock):
    sale(seats=1, fans=5)
    before = store.fan(fan_id(2))
    join([2, 2], clock())
    assert store.fan(fan_id(2)) == before
    assert store.get("QUEUE", "QUEUE")["tail"] == 5


# ---------- expired holds ----------

def test_expired_hold_goes_back_on_sale_without_any_timer(sale, clock):
    sale(seats=1, fans=2)
    first = next(n for n in (0, 1) if store.fan(fan_id(n))["state"] == "in")
    old = store.hold(fan_id(first))[0]
    clock.skip(299)
    gate.handler({"action": "tick"}, None)
    assert store.fan(fan_id(1 - first))["state"] == "waiting"
    clock.skip(1)
    gate.handler({"action": "tick"}, None)
    assert buy(1 - first)["state"] == "paid"
    # The first fan pays too late: refunded, and the seat stays with its new owner.
    assert store.pay(fan_id(first), old["hold_id"], True)["state"] == "refunded"
    assert store.pay(fan_id(first), old["hold_id"], True)["state"] == "refunded"
    assert len(everyone("TICKET")) == 1
    assert store.seats()[0]["fan"] == fan_id(1 - first)


def test_old_timer_cannot_free_someone_elses_hold(sale, clock):
    sale(seats=1, fans=2)
    first = next(n for n in (0, 1) if store.fan(fan_id(n))["state"] == "in")
    old = store.hold(fan_id(first))[0]
    assert store.release("001", old["hold_id"], fan_id(first)) is False   # too early
    clock.skip(300)
    gate.handler({"action": "tick"}, None)
    new = store.hold(fan_id(1 - first))[0]
    assert store.release("001", old["hold_id"], fan_id(first)) is False
    assert store.seats()[0]["hold_id"] == new["hold_id"]


def test_release_timer_frees_the_seat(sale, clock):
    sale(seats=1, fans=1)
    call("POST /hold", 0)
    clock.skip(301)
    # The real message is waiting in the queue with its delay. Hand over a copy now.
    waiting = api.client("sqs").get_queue_attributes(
        QueueUrl=os.environ["RELEASE_QUEUE"],
        AttributeNames=["ApproximateNumberOfMessagesDelayed"])["Attributes"]
    assert int(waiting["ApproximateNumberOfMessagesDelayed"]) >= 1
    seat = store.seats()[0]
    worker.release_handler(local.sqs_event([json.dumps(
        {"seat": "001", "hold_id": seat["hold_id"], "fan": fan_id(0)})], clock()), None)
    assert store.seats()[0]["state"] == "free"
    assert store.fan(fan_id(0))["state"] == "lapsed"


def test_pay_and_takeover_race_at_the_deadline(sale, clock):
    """The hold ends while the fan is paying and another fan wants the seat."""
    sale(seats=1, fans=2)
    first = next(n for n in (0, 1) if store.fan(fan_id(n))["state"] == "in")
    old = store.hold(fan_id(first))[0]
    clock.skip(300)
    gate.handler({"action": "tick"}, None)
    clock.t -= 1   # one server's clock is a second behind the other's
    results = together([lambda: store.pay(fan_id(first), old["hold_id"], True),
                        lambda: buy(1 - first)])
    assert len(everyone("TICKET")) == 1
    paid = [r for r in results if isinstance(r, dict) and r["state"] == "paid"]
    assert len(paid) == 1


def test_slow_clock_cannot_sell_a_seat_that_moved_on(sale, clock):
    """The seat already belongs to someone else, but this server's clock is behind."""
    sale(seats=1, fans=2)
    first = next(n for n in (0, 1) if store.fan(fan_id(n))["state"] == "in")
    old = store.hold(fan_id(first))[0]
    clock.skip(300)
    gate.handler({"action": "tick"}, None)
    new = store.hold(fan_id(1 - first))[0]
    clock.t -= 1
    with pytest.raises(store.Busy):
        store.pay(fan_id(first), old["hold_id"], True)
    assert not everyone("TICKET") and store.seats()[0]["hold_id"] == new["hold_id"]
    clock.t += 1
    assert store.pay(fan_id(first), old["hold_id"], True)["state"] == "refunded"


# ---------- payments ----------

def test_failed_payment_keeps_the_seat_and_can_be_retried(sale, clock):
    sale(seats=1, fans=1)
    h = store.hold(fan_id(0))[0]
    assert store.pay(fan_id(0), h["hold_id"], False)["state"] == "declined"
    assert store.seats()[0]["state"] == "held" and not everyone("TICKET")
    assert store.pay(fan_id(0), h["hold_id"], True)["state"] == "paid"


def test_cannot_pay_for_someone_elses_hold(sale):
    sale(seats=2, fans=2)
    h = store.hold(fan_id(0))[0]
    with pytest.raises(store.Refused, match="unknown_hold"):
        store.pay(fan_id(1), h["hold_id"], True)
    store.pay(fan_id(0), h["hold_id"], True)
    with pytest.raises(store.Refused, match="unknown_hold"):
        store.pay(fan_id(1), h["hold_id"], True)


# ---------- check-in ----------

def test_ticket_checks_in_once_even_at_two_doors(sale):
    sale(seats=1, fans=1)
    code = buy(0)["ticket"]
    results = together([lambda: store.check_in(code)["result"]] * 8)
    assert Counter(results) == {"ok": 1, "already_used": 7}


def test_forged_ticket(sale):
    sale(seats=1, fans=1)
    buy(0)
    assert store.check_in("001." + "0" * 32)["result"] == "invalid"
    assert store.check_in("999." + "0" * 32)["result"] == "invalid"


# ---------- queue and draw ----------

def test_draw_matches_what_we_publish(sale):
    sale(seats=1, fans=30)
    public = local.read_public("draw.json")
    assert draw.fingerprint(public["seed"]) == local.read_public("status.json")["seed_hash"]
    assert public["order"] == draw.order(public["seed"], [fan_id(n) for n in range(30)])
    numbers = {f["fan"]: f["number"] for f in everyone("FAN")}
    assert [numbers[f] for f in public["order"]] == list(range(1, 31))


def test_draw_continues_after_a_crash(sale, table, clock, monkeypatch):
    monkeypatch.setattr(store, "FANS_PER_WRITE", 7)
    real, calls = store.all_or_nothing, []

    def crash_on_third_write(actions):
        if "QUEUE" in str(actions[0]) and "tail" in str(actions[0]) and "Update" in actions[0]:
            calls.append(1)
            if len(calls) == 3:
                raise ConnectionError("power cut")
        return real(actions)
    monkeypatch.setattr(store, "all_or_nothing", crash_on_third_write)
    with pytest.raises(ConnectionError):
        sale(seats=1, fans=30, let_in=False)
    join([100], clock())   # a late fan slips in before the retry
    gate.handler({"action": "draw"}, None)
    numbers = {f["fan"]: f["number"] for f in everyone("FAN")}
    order = draw.order(local.SEED, [fan_id(n) for n in range(30)])
    assert [numbers[f] for f in order] == list(range(1, 31))
    assert numbers[fan_id(100)] == 31


def test_a_place_never_changes(sale):
    sale(seats=1, fans=3)
    assert store.all_or_nothing([store._set_number(fan_id(1), 99)]) is False
    assert store.fan(fan_id(1))["number"] <= 3


def test_late_fans_queue_behind_the_draw_without_gaps(sale, clock):
    sale(seats=1, fans=10)
    together([lambda i=i: join(range(100 + i * 10, 110 + i * 10), clock()) for i in range(6)])
    fans = everyone("FAN")
    assert sorted(f["number"] for f in fans) == list(range(1, 71))
    assert all(f["number"] > 10 for f in fans if not f["early"])


def test_join_saved_during_the_draw_still_gets_a_number(sale):
    sale(seats=1, fans=3)
    store.join_unnumbered(fan_id(50), store.now(), False)
    assert call("GET /me", 50)[1]["number"] == 4


def test_missed_turn_frees_the_place_and_fan_can_requeue(sale, clock):
    sale(seats=1, fans=2)
    first = next(n for n in (0, 1) if store.fan(fan_id(n))["state"] == "in")
    clock.skip(120)
    assert call("POST /hold", first) == (409, {"error": "turn_missed"})
    status, me = call("POST /requeue", first)
    assert (status, me["state"], me["number"]) == (200, "waiting", 3)
    gate.handler({"action": "tick"}, None)
    assert store.fan(fan_id(1 - first))["state"] == "in"
    clock.skip(120)
    gate.handler({"action": "tick"}, None)
    assert buy(first)["state"] == "paid"


def test_waiting_fan_cannot_requeue_or_hold(sale):
    sale(seats=1, fans=2)
    waiting = next(n for n in (0, 1) if store.fan(fan_id(n))["state"] == "waiting")
    number = store.fan(fan_id(waiting))["number"]
    assert call("POST /hold", waiting) == (409, {"error": "not_your_turn"})
    call("POST /requeue", waiting)
    assert store.fan(fan_id(waiting))["number"] == number


def test_junk_joins_are_dropped(table, clock):
    t = clock()
    gate.handler({"action": "open", "sale_at": t + 60, "ends_at": t + 100}, None)
    worker.join_handler(local.sqs_event(
        ["", "[]", "null", "{}", '{"fan": 7}', '{"fan": "FAN"}', json.dumps({"fan": "A" * 64})],
        t), None)
    assert not everyone("FAN")


# ---------- the API ----------

def test_whole_journey_through_the_api(sale):
    sale(seats=2, fans=1)
    assert call("GET /me", 0)[1]["state"] == "in"
    held = call("POST /hold", 0)[1]
    status, order = call("POST /pay", 0, {"hold_id": held["hold_id"], "test_result": "approve"})
    assert (status, order["state"]) == (200, "paid")
    assert call("GET /me", 0)[1]["ticket"] == order["ticket"]
    assert call("POST /checkin", body={"code": order["ticket"]}) == (401, {"error": "not_allowed"})
    ok = call("POST /checkin", body={"code": order["ticket"]}, staff=local.STAFF_KEY)
    assert ok[1]["result"] == "ok"
    stats = call("GET /stats", staff=local.STAFF_KEY)[1]
    assert (stats["sold"], stats["free"], stats["held"], stats["queue"]) == (1, 1, 0, 1)


def test_bad_requests(sale):
    sale(seats=1, fans=1)
    assert call("GET /me")[0] == 401
    assert call("GET /me", 99)[1] == {"state": "joining"}
    assert call("POST /pay", 0, {"hold_id": "x", "test_result": "approve"})[0] == 400
    assert call("POST /pay", 0, {"hold_id": "0" * 32, "test_result": "maybe"})[0] == 400
    assert call("POST /pay", 0, {"hold_id": "0" * 32, "test_result": "approve"})[0] == 409
    bad = api.handler({"routeKey": "POST /pay", "headers": {"x-fan-secret": secret(0)},
                       "body": "{oops"}, None)
    assert bad["statusCode"] == 400


def test_erase_only_after_the_sale(sale, clock):
    sale(seats=2, fans=3)
    buy(next(n for n in range(3) if store.fan(fan_id(n))["state"] == "in"))
    with pytest.raises(ValueError):
        gate.handler({"action": "erase"}, None)
    clock.skip(7000)
    gate.handler({"action": "erase"}, None)
    assert scan() == []


# ---------- the clock ----------

def test_real_step_functions_definition_sells_out(table, clock, monkeypatch):
    monkeypatch.setenv("SEATS", "3")
    t = clock()

    def wait(seconds):
        if isinstance(seconds, str):
            clock.t = t + 60
        else:
            clock.skip(seconds)

    def fans_act(state):
        if state == "WaitForSale":
            join(range(5), clock())
        if state == "Pause":
            for n in range(5):
                if store.fan(fan_id(n))["state"] == "in":
                    buy(n)
    seen = local.run_clock(gate.handler, {"sale_at": t + 60, "ends_at": t + 600}, wait, fans_act)
    assert seen[-1] == "Closed" and len(everyone("TICKET")) == 3
    final = local.read_public("status.json")
    assert (final["state"], final["seats_left"]) == ("closed", 0)
