"""Reads the two queues: fans joining, and holds that ran out of time."""
import json
import re

import store

FAN_ID = re.compile(r"[0-9a-f]{64}")


def join_handler(event, context):
    """Save a batch of joins. If this fails, SQS delivers the batch again."""
    joins = {}
    for record in event["Records"]:
        try:
            fan_id = json.loads(record["body"])["fan"]
        except (ValueError, KeyError, TypeError):
            continue   # junk from the public internet: drop it, retrying cannot help
        if isinstance(fan_id, str) and FAN_ID.fullmatch(fan_id):
            sent = int(record["attributes"]["SentTimestamp"]) // 1000
            joins[fan_id] = min(sent, joins.get(fan_id, sent))
    if not joins:
        return
    drop = store.drop()
    if not drop:
        raise RuntimeError("the drop is not set up yet")
    if drop["state"] == "closed":
        return
    if drop["state"] == "selling":
        store.join_numbered(joins)
        return
    for fan_id, joined_at in joins.items():
        early = drop["state"] == "open" and joined_at < drop["sale_at"]
        store.join_unnumbered(fan_id, joined_at, early)   # a repeat is refused, harmlessly
    if store.drop()["state"] == "selling":
        store.give_missing_numbers(joins)   # the draw finished while we were saving


def release_handler(event, context):
    for record in event["Records"]:
        hold = json.loads(record["body"])
        store.release(hold["seat"], hold["hold_id"], hold["fan"])
