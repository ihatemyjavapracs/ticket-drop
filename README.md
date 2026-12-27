# Ticket drop

Sells 500 college fest tickets fairly when thousands of people click at the same second, on AWS
serverless. No seat can be sold twice, and a random draw decides the queue, not the fastest wifi.

**Status:** backend built and tested on one computer. Not yet deployed to AWS. Website next.

## Measured so far (local only)

One full sale: **1,000 simulated fans, 500 seats, 28,489 requests, 0 server errors, and 0 seats
sold twice.** Fans double-clicked every hold and payment, some missed their turn or walked away,
and 26 paid too late and were refunded. A separate script counted tickets per seat straight from
the database.

| Part | In this test |
|---|---|
| Our Python code and the Step Functions definition | Real |
| Database | DynamoDB Local, made by Amazon |
| SQS, S3, SSM | Imitated by moto |
| API Gateway, Lambda scaling, IAM permissions | Not tested yet |

Holds were cut to 20 seconds and turns to 15 so that expiries happened during the test. Response
times are left out on purpose: they describe one computer, not AWS.

## Run it yourself

You need Python 3.13 and DynamoDB Local on port 8000. With Docker:

    docker run -d -p 8000:8000 amazon/dynamodb-local

Then, in PowerShell:

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements-dev.txt
    pytest
    cfn-lint template.yaml

For the full sale, install [k6](https://k6.io), start `python load/local_server.py 500 20 9000`, wait for
"ready", then in a second window:

    k6 run -e API=http://127.0.0.1:9000 -e STATUS=http://127.0.0.1:9000/status.json -e FANS=1000 load/drop.js

## Find your way around

| Path | What it is |
|---|---|
| `src/store.py` | Every rule that protects a seat |
| `src/api.py`, `src/worker.py`, `src/gate.py` | What fans call, the queue readers, the sale's clock |
| `src/draw.py` | The random draw, small enough to check by hand |
| `template.yaml`, `clock.asl.json` | All the AWS parts |
| `tests/`, `load/` | Automated tests, load test and the independent audit |
| `docs/decisions/` | Ten one-page decisions: options, choice, reason, trade-off |
| `NOTES.md` | Each part in plain words |
