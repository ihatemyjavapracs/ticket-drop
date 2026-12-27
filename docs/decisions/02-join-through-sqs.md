# 2. Joining: API Gateway straight into SQS

**Options:** Lambda function URL; API Gateway to Lambda; API Gateway to SQS.

**Chosen:** API Gateway to SQS.

**Why:** new AWS accounts start with reduced Lambda limits, reported as 10 at once. SQS takes the rush instead.

**Trade-off:** API Gateway costs $1.05 per million calls in Mumbai, and a fan's place is confirmed a moment later, not instantly.
