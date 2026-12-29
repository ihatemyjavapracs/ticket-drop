# Ticket drop

Sells 500 college fest tickets fairly when thousands of people click at the same second, on AWS
serverless. No seat can be sold twice, and a random draw decides the queue, not the fastest wifi.

**[Try the demo](https://ihatemyjavapracs.github.io/ticket-drop/)** (sample data, runs in your browser)

![The event page, and the waiting room where a rising tide shows your place](docs/website.png)

**Status:** backend and website built and tested on one computer. Not yet deployed to AWS.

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

The website was also used against the real backend code in Chrome, on desktop and phone sizes: join,
wait, hold, let a hold expire, decline, pay, scan the QR, and get refused at the second scan. Every
screen passes the axe accessibility checks, and buying works with the keyboard alone.

## Run it yourself

You need Python 3.13 and DynamoDB Local on port 8000. With Docker:

    docker run -d -p 8000:8000 amazon/dynamodb-local

Then, in PowerShell:

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements-dev.txt
    pytest
    cfn-lint template.yaml

To see the website with the real backend, run `python load/local_server.py 500 60 9000` and open
http://127.0.0.1:9000. The staff key there is `local-staff-key`. For the website demo alone, run
`python -m http.server 8100 -d site` and open http://127.0.0.1:8100.

For the full sale, install [k6](https://k6.io), start `python load/local_server.py 500 20 9000`, wait for
"ready", then in a second window:

    k6 run -e API=http://127.0.0.1:9000 -e STATUS=http://127.0.0.1:9000/status.json -e FANS=1000 load/drop.js

## Put it on AWS

You need only the [AWS CLI](https://aws.amazon.com/cli/) 2.32 or newer, signed in with `aws login`, so no AWS
keys are stored. In PowerShell:

    powershell -ExecutionPolicy Bypass -File aws\deploy.ps1
    powershell -ExecutionPolicy Bypass -File aws\sale.ps1 -Minutes 3
    powershell -ExecutionPolicy Bypass -File aws\teardown.ps1

`teardown.ps1` deletes everything and then looks for anything left behind. Nothing is billed by the
hour. The estimate is about $0.13 for a 500-person sale. The website shows the demo by default; add
`?live` to its address to use the deployed backend.

## Find your way around

| Path | What it is |
|---|---|
| `src/store.py` | Every rule that protects a seat |
| `src/api.py`, `src/worker.py`, `src/gate.py` | What fans call, the queue readers, the sale's clock |
| `src/draw.py` | The random draw, small enough to check by hand |
| `site/` | The website. No framework and no build step. `demo.js` holds the sample data |
| `template.yaml`, `clock.asl.json` | All the AWS parts |
| `aws/` | Deploy, start a sale, remove everything |
| `tests/`, `load/` | Automated tests, load test and the independent audit |
| `docs/decisions/` | Ten one-page decisions: options, choice, reason, trade-off |
| `NOTES.md` | Each part in plain words |

High Tide is a made-up fest. Fonts: Bowlby One and Barlow (SIL Open Font License). QR codes:
qrcode-generator by Kazuhiko Arase (MIT). The artwork was made for this project.
