# 4. Seats: one DynamoDB record per seat

**Options:** a single "seats left" counter; one record per seat; a relational database.

**Chosen:** one record per seat, with conditional writes.

**Why:** a repeated release can push a counter too high and oversell. A seat record can only be in one state. A relational database would work, but typically bills by the hour.

**Trade-off:** finding a free seat takes a lookup and sometimes a second try.
