"""Local stand-ins for the parts of AWS that are not our code."""
import json
import os
import pathlib
import uuid

import boto3

ROOT = pathlib.Path(__file__).parent.parent
SEED, STAFF_KEY = "local-test-seed", "local-staff-key"


def create_table(name):
    boto3.client("dynamodb").create_table(
        TableName=name, BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("pk", "sk")],
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"},
                   {"AttributeName": "sk", "KeyType": "RANGE"}])


def create_cloud(url):
    """Queues, bucket and secrets, inside moto."""
    for service in ("SQS", "S3", "SSM"):
        os.environ[f"AWS_ENDPOINT_URL_{service}"] = url
    sqs = boto3.client("sqs")
    for variable in ("JOIN_QUEUE", "RELEASE_QUEUE", "JOIN_DLQ", "RELEASE_DLQ"):
        os.environ[variable] = sqs.create_queue(QueueName=variable)["QueueUrl"]
    boto3.client("s3").create_bucket(
        Bucket="status", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    ssm = boto3.client("ssm")
    ssm.put_parameter(Name="/seed", Value=SEED, Type="SecureString")
    ssm.put_parameter(Name="/staff-key", Value=STAFF_KEY, Type="SecureString")
    os.environ.update(STATUS_BUCKET="status", SEED_PARAMETER="/seed",
                      STAFF_KEY_PARAMETER="/staff-key")


def read_public(name):
    return json.loads(boto3.client("s3").get_object(Bucket="status", Key=name)["Body"].read())


def sqs_event(messages, sent_at):
    return {"Records": [{"messageId": uuid.uuid4().hex, "body": m,
                         "attributes": {"SentTimestamp": str(sent_at * 1000)}}
                        for m in messages]}


def run_clock(gate_handler, start, wait, on_state=lambda name: None):
    """Walk the real Step Functions definition: tasks, waits and choices.
    Retries are not imitated, so any error here fails the test."""
    machine = json.loads((ROOT / "clock.asl.json").read_text())
    data, name, seen = dict(start), machine["StartAt"], []

    def read(path):
        value = data
        for part in path.removeprefix("$.").split("."):
            value = value[part]
        return value

    while True:
        state = machine["States"][name]
        seen.append(name)
        on_state(name)
        if state["Type"] == "Task":
            event = {k.removesuffix(".$"): read(v) if k.endswith(".$") else v
                     for k, v in state["Parameters"].items()}
            result = gate_handler(event, None)
            if state["ResultPath"]:
                data[state["ResultPath"].removeprefix("$.")] = result
        elif state["Type"] == "Wait":
            wait(state["Seconds"] if "Seconds" in state else read(state["TimestampPath"]))
        elif state["Type"] == "Choice":
            rule = state["Choices"][0]
            name = rule["Next"] if read(rule["Variable"]) is rule["BooleanEquals"] else state["Default"]
            continue
        elif state["Type"] == "Succeed":
            return seen
        name = state["Next"]
