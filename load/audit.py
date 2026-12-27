"""Counts tickets per seat straight from the table. It shares no code with the app,
so it cannot repeat the app's own mistakes.   python load/audit.py <table>"""
import collections
import sys

import boto3

items = [i for page in boto3.client("dynamodb").get_paginator("scan").paginate(
    TableName=sys.argv[1], ConsistentRead=True) for i in page["Items"]]
kind = collections.defaultdict(list)
for i in items:
    kind[i["sk"]["S"] if i["pk"]["S"] != "SEAT" else "SEAT"].append(i)


def values(items, name):
    return [list(i[name].values())[0] for i in items if name in i]


tickets, paid = kind["TICKET"], [o for o in kind["ORDER"] if o["state"]["S"] == "paid"]
sold = [s for s in kind["SEAT"] if s["state"]["S"] == "sold"]
seat_of = [t["code"]["S"].split(".")[0] for t in tickets]
numbers = sorted(int(n) for i in items if i["pk"]["S"].startswith("PLACE#") for n in values([i], "sk"))
problems = {
    "seats with more than one ticket": len(seat_of) - len(set(seat_of)),
    "seats with more than one paid order": len(paid) - len(set(values(paid, "seat"))),
    "fans with more than one ticket": len(tickets) - len(set(values(tickets, "fan"))),
    "paid orders without a matching ticket": len(set(values(paid, "ticket")) ^ set(values(tickets, "code"))),
    "sold seats without a ticket, or tickets for unsold seats": len(set(values(sold, "sk")) ^ set(seat_of)),
    "gaps or repeats in queue numbers": sum(a != b for a, b in enumerate(numbers, 1)),
    "fans without a queue number": sum("number" not in f for f in kind["FAN"]),
}
print(f"fans {len(kind['FAN'])}   seats {len(kind['SEAT'])}   sold {len(sold)}   "
      f"tickets {len(tickets)}   refunded orders {len(kind['ORDER']) - len(paid)}")
for name, count in problems.items():
    print(f"{'ok ' if count == 0 else 'BAD'} {name}: {count}")
sys.exit(any(problems.values()))
