"""Tests run our real code against DynamoDB Local (made by Amazon) and moto,
which imitates SQS, S3 and SSM. No AWS account is used and nothing costs money."""
import os
import uuid

import boto3
import pytest
from moto.server import ThreadedMotoServer

os.environ.update(AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                  AWS_DEFAULT_REGION="ap-south-1")
os.environ.setdefault("AWS_ENDPOINT_URL_DYNAMODB", "http://127.0.0.1:8000")

import local   # noqa: E402  (needs the settings above)
import store   # noqa: E402


@pytest.fixture(scope="session")
def cloud():
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0)
    server.start()
    host, port = server.get_host_and_port()
    local.create_cloud(f"http://{host}:{port}")
    yield
    server.stop()


class Clock:
    """Lets a test jump forward five minutes without waiting for them."""
    def __init__(self):
        self.t = 1_800_000_000

    def __call__(self):
        return self.t

    def skip(self, seconds):
        self.t += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(store, "now", c)
    return c


@pytest.fixture
def table(cloud, clock):
    name = "t-" + uuid.uuid4().hex
    local.create_table(name)
    os.environ["TABLE"] = name
    yield name
    boto3.client("dynamodb").delete_table(TableName=name)
