"""Runs the backend and the website on this computer, without AWS.

    python load/local_server.py <seats> <seconds until the sale> <port>

Open http://127.0.0.1:<port>/ to use the website, or point k6 at it.

Real: our Python code, the Step Functions definition, DynamoDB Local.
Imitated: API Gateway (a small web server), SQS and S3 (moto), Lambda scaling
(a fixed number of threads). So timings here say nothing about AWS timings.
"""
import atexit
import json
import logging
import mimetypes
import os
import pathlib
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

root = pathlib.Path(__file__).resolve().parent.parent
site = root / "site"
sys.path[:0] = [str(root / "src"), str(root / "tests")]
seats, delay, port = map(int, sys.argv[1:4])
os.environ.update(AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                  AWS_DEFAULT_REGION="ap-south-1", TABLE="load", SEATS=str(seats))
os.environ.setdefault("AWS_ENDPOINT_URL_DYNAMODB", "http://127.0.0.1:8000")
os.environ.setdefault("HOLD_SECONDS", "20")   # short, so expired holds happen in the test
os.environ.setdefault("TURN_SECONDS", "15")

import boto3   # noqa: E402
import api   # noqa: E402
import gate   # noqa: E402
import local   # noqa: E402
import worker   # noqa: E402

# moto gets its own process, so imitating AWS does not slow our code down.
moto = subprocess.Popen([sys.executable, "-m", "moto.server", "-H", "127.0.0.1",
                         "-p", str(port + 1)], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
atexit.register(moto.terminate)
signal.signal(signal.SIGTERM, lambda *_: sys.exit())
for _ in range(100):
    try:
        socket.create_connection(("127.0.0.1", port + 1), 1).close()
        break
    except OSError:
        time.sleep(0.1)
local.create_cloud(f"http://127.0.0.1:{port + 1}")
db = boto3.client("dynamodb")
if "load" in db.list_tables()["TableNames"]:
    db.delete_table(TableName="load")
local.create_table("load")
sqs = api.client("sqs")
lambda_slots = threading.Semaphore(10)   # what a new AWS account may allow


def pump(queue, handler):
    while True:
        got = sqs.receive_message(QueueUrl=os.environ[queue], MaxNumberOfMessages=10,
                                  WaitTimeSeconds=1, AttributeNames=["SentTimestamp"])
        messages = got.get("Messages", [])
        if not messages:
            continue
        try:
            with lambda_slots:
                handler({"Records": [{"body": m["Body"], "attributes": m["Attributes"]}
                                     for m in messages]}, None)
        except Exception:
            logging.exception("%s will be retried", queue)
            continue
        for m in messages:
            sqs.delete_message(QueueUrl=os.environ[queue], ReceiptHandle=m["ReceiptHandle"])


def copy_status_file():
    """S3 serves this file without our code. Copy it out, so reading it is cheap here too."""
    global status_file
    while True:
        try:
            status_file = json.dumps(local.read_public("status.json"))
        except Exception:
            pass   # not written yet
        time.sleep(0.5)


status_file = "{}"


class Door(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0))).decode()
        route = f"{self.command} {self.path}"
        if route == "POST /join":
            sqs.send_message(QueueUrl=os.environ["JOIN_QUEUE"], MessageBody=body)
            answer = {"statusCode": 200, "body": "{}"}
        elif route == "GET /status.json":
            answer = {"statusCode": 200, "body": status_file}
        elif route == "GET /draw.json":
            try:
                answer = {"statusCode": 200, "body": json.dumps(local.read_public("draw.json"))}
            except Exception:
                answer = {"statusCode": 404, "body": "{}"}
        elif route in api.ROUTES:
            try:
                with lambda_slots:
                    answer = api.handler({
                        "routeKey": route, "body": body,
                        "headers": {k.lower(): v for k, v in self.headers.items()}}, None)
            except Exception:
                logging.exception(route)
                answer = {"statusCode": 500, "body": "{}"}
        else:
            return self.send_site_file()
        data = answer["body"].encode()
        self.send_response(answer["statusCode"])
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do

    def send_site_file(self):
        """The website, with config.js pointing at this server instead of the demo."""
        name = self.path.split("?")[0].lstrip("/") or "index.html"
        file = (site / name).resolve()
        if name == "config.js":
            here = f"http://{self.headers['host']}"
            data = (f"export const API_URL = '{here}';\n"
                    f"export const STATUS_URL = '{here}/status.json';\n"
                    "export const ALWAYS_LIVE = true;\n").encode()
        elif self.command == "GET" and file.is_relative_to(site) and file.is_file():
            data = file.read_bytes()
        else:
            data = None
        self.send_response(404 if data is None else 200)
        kind = "text/javascript" if name.endswith(("js", "mjs")) else mimetypes.guess_type(name)[0]
        self.send_header("content-type", kind or "application/octet-stream")
        self.send_header("content-length", str(len(data or b"")))
        self.end_headers()
        self.wfile.write(data or b"")

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 2048
    daemon_threads = True


def wait(moment):
    if isinstance(moment, str):
        time.sleep(max(0, sale_at - time.time()))
    else:
        time.sleep(moment)


threading.Thread(target=copy_status_file, daemon=True).start()
for _ in range(3):
    threading.Thread(target=pump, args=("JOIN_QUEUE", worker.join_handler), daemon=True).start()
for _ in range(2):
    threading.Thread(target=pump, args=("RELEASE_QUEUE", worker.release_handler), daemon=True).start()
threading.Thread(target=Server(("127.0.0.1", port), Door).serve_forever, daemon=True).start()
sale_at = int(time.time()) + delay
print("ready", flush=True)
local.run_clock(gate.handler, {"sale_at": sale_at, "ends_at": sale_at + 1200}, wait)
print(f"sale closed {int(time.time()) - sale_at} seconds after it began", flush=True)
time.sleep(3600)   # stay up so the result can be checked; stop with Ctrl+C
