# 5. Hold expiry: a time on the seat, plus an SQS delay

**Options:** DynamoDB TTL; EventBridge Scheduler; Step Functions wait; expiry time plus SQS delay.

**Chosen:** expiry time plus a 5-minute SQS delay.

**Why:** correctness comes from comparing times during the write, so no timer has to be punctual. TTL can take days.

**Trade-off:** the seats-left number can lag a few seconds behind the truth.
