"""Run and verify one scheduled-ingest execution against the deployed stack."""
from __future__ import annotations

import json
import sys
import time
from urllib.request import urlopen

import boto3


def main(state_machine_arn: str, table_name: str, api: str) -> None:
    sf = boto3.client("stepfunctions")
    started = sf.start_execution(stateMachineArn=state_machine_arn, input="{}")
    arn = started["executionArn"]
    print(f"Started live ingest execution: {arn}")
    deadline = time.time() + 360
    while time.time() < deadline:
        result = sf.describe_execution(executionArn=arn)
        status = result["status"]
        if status in ("SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"):
            break
        time.sleep(10)
    else:
        raise TimeoutError(f"live ingest did not finish; execution={arn}")
    if status != "SUCCEEDED":
        raise RuntimeError(f"live ingest {status}: {result.get('cause') or result.get('error')} (execution {arn})")

    table = boto3.resource("dynamodb").Table(table_name)
    scan = table.scan(Select="COUNT", ConsistentRead=True)
    count = scan["Count"]
    while "LastEvaluatedKey" in scan:
        scan = table.scan(Select="COUNT", ConsistentRead=True, ExclusiveStartKey=scan["LastEvaluatedKey"])
        count += scan["Count"]
    if count < 1:
        raise RuntimeError("ingest succeeded but DynamoDB has no station readings")

    with urlopen(f"{api.rstrip('/')}/api/recommend?mode=live", timeout=60) as response:
        payload = json.loads(response.read())
    if not payload.get("rows") or payload.get("mode", {}).get("kind") != "LIVE":
        raise RuntimeError("live recommendation endpoint did not return LIVE rows")
    print(f"Live ingest: SUCCEEDED; DynamoDB station rows={count}")
    print(f"Live recommendation: {len(payload['rows'])} rows; {payload.get('advice', '')}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: python deploy/live_check.py <state-machine-arn> <table-name> <api-url>")
    main(sys.argv[1], sys.argv[2], sys.argv[3])
