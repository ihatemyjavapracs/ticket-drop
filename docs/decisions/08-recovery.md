# 8. Recovery: a temporary second-region copy

**Options:** restore from backup; permanent second region; temporary copy for the drill.

**Chosen:** temporary copy, with writes in one region only.

**Why:** it shows a realistic small data loss for a few cents.

**Trade-off:** in normal running there is no live copy, so a real regional outage would stop sales.
