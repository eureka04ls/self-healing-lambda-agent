"""Self-Healing Lambda Deployer — a Strands agent that writes, deploys, tests,
and fixes AWS Lambda functions on its own.

Usage:
  python self_healing_deployer.py "Build an API that converts Celsius to Fahrenheit"
  python self_healing_deployer.py "Fix my function agentdash-order-total"
"""

import base64
import io
import json
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone

import boto3
from botocore.exceptions import ClientError
from strands import Agent, tool
from strands.models import BedrockModel

REGION = "us-west-2"
MODEL_ID = "us.anthropic.claude-opus-4-6-v1"
PREFIX = "agentdash-"
ROLE_NAME = "agentdash-lambda-role"
RUNTIME = "python3.12"

session = boto3.Session(region_name=REGION)
lam = session.client("lambda")
logs = session.client("logs")
iam = session.client("iam")
cw = session.client("cloudwatch")
SNAPSHOTS: dict[str, str] = {}  # function name -> pre-fix version number


# ---------- pretty terminal trace (for the demo) ----------
C = {"blue": "\033[94m", "green": "\033[92m", "red": "\033[91m", "yellow": "\033[93m", "dim": "\033[2m", "end": "\033[0m"}


def trace(color: str, icon: str, msg: str) -> None:
    print(f"\n{C[color]}{icon} {msg}{C['end']}", flush=True)


# ---------- helpers ----------
def _safe_name(name: str) -> str:
    return name if name.startswith(PREFIX) else PREFIX + name


def _zip(code: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("lambda_function.py", code)
    return buf.getvalue()


def _ensure_role() -> str:
    try:
        return iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        trust = {
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}],
        }
        arn = iam.create_role(RoleName=ROLE_NAME, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        iam.attach_role_policy(RoleName=ROLE_NAME, PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole")
        time.sleep(10)  # IAM propagation
        return arn


# ---------- agent tools ----------
@tool
def deploy_lambda(function_name: str, code: str) -> str:
    """Create or update a Python 3.12 Lambda function. The code must define
    lambda_handler(event, context) in a single file (lambda_function.py).
    Only the standard library and boto3 are available.

    Args:
        function_name: Short name for the function (prefix agentdash- is added automatically).
        code: Full Python source code of lambda_function.py.
    """
    name = _safe_name(function_name)
    trace("blue", "🚀", f"Deploying {name} ({len(code.splitlines())} lines)")
    zipped = _zip(code)
    try:
        lam.get_function(FunctionName=name)
        if name not in SNAPSHOTS:  # safety net: freeze the original code before the first change
            v = lam.publish_version(FunctionName=name, Description="agentdash: pre-fix snapshot")["Version"]
            SNAPSHOTS[name] = v
            trace("dim", "📸", f"Snapshot of original code saved as version {v}")
        lam.update_function_code(FunctionName=name, ZipFile=zipped)
        lam.get_waiter("function_updated_v2").wait(FunctionName=name)
        action = "updated"
    except lam.exceptions.ResourceNotFoundException:
        role = _ensure_role()
        for attempt in range(6):
            try:
                lam.create_function(
                    FunctionName=name, Runtime=RUNTIME, Role=role,
                    Handler="lambda_function.lambda_handler", Code={"ZipFile": zipped},
                    Timeout=15, MemorySize=256,
                    Tags={"project": "agent-dash"},
                )
                break
            except ClientError as e:
                if "role" in str(e).lower() and attempt < 5:
                    time.sleep(5)
                    continue
                raise
        lam.get_waiter("function_active_v2").wait(FunctionName=name)
        action = "created"
    trace("green", "✅", f"{name} {action}")
    return f"Function {name} {action} successfully."


@tool
def invoke_lambda(function_name: str, payload: str) -> str:
    """Invoke a Lambda function with a JSON payload and return the status,
    response body, and the tail of its execution log.

    Args:
        function_name: Function name.
        payload: JSON string sent as the event.
    """
    name = _safe_name(function_name)
    trace("yellow", "🧪", f"Testing {name} with {payload}")
    r = lam.invoke(FunctionName=name, Payload=payload.encode(), LogType="Tail")
    body = r["Payload"].read().decode()
    log_tail = base64.b64decode(r.get("LogResult", "")).decode(errors="replace")
    err = r.get("FunctionError")
    if err:
        trace("red", "💥", f"FAILED: {body[:200]}")
    else:
        trace("green", "✔", f"OK: {body[:200]}")
    return json.dumps({"function_error": err, "response": body, "log_tail": log_tail[-2500:]})


@tool
def read_recent_logs(function_name: str, minutes: int = 30) -> str:
    """Read recent ERROR/Traceback lines from CloudWatch Logs for a function.

    Args:
        function_name: Function name.
        minutes: How far back to look.
    """
    name = _safe_name(function_name)
    trace("blue", "🔎", f"Reading CloudWatch Logs for {name}")
    try:
        r = logs.filter_log_events(
            logGroupName=f"/aws/lambda/{name}",
            startTime=int((time.time() - minutes * 60) * 1000),
            filterPattern="?ERROR ?Traceback ?Exception ?Task",
            limit=50,
        )
    except logs.exceptions.ResourceNotFoundException:
        return "No log group yet."
    lines = [e["message"].rstrip() for e in r.get("events", [])]
    return "\n".join(lines[-40:]) or "No error lines found."


@tool
def find_failing_functions(hours: int = 1) -> str:
    """Scan CloudWatch metrics for agentdash- Lambda functions that had errors recently.
    Use this first when the user doesn't name a specific function.

    Args:
        hours: Look-back window in hours.
    """
    trace("blue", "🛰", f"Patrolling CloudWatch metrics for failing functions (last {hours}h)")
    names = [
        f["FunctionName"]
        for page in lam.get_paginator("list_functions").paginate()
        for f in page["Functions"]
        if f["FunctionName"].startswith(PREFIX)
    ]
    if not names:
        return "No agentdash- functions found."
    end = datetime.now(timezone.utc)
    queries = [
        {
            "Id": f"m{i}",
            "MetricStat": {
                "Metric": {"Namespace": "AWS/Lambda", "MetricName": metric, "Dimensions": [{"Name": "FunctionName", "Value": n}]},
                "Period": 60, "Stat": "Sum",
            },
        }
        for i, (n, metric) in enumerate((n, m) for n in names for m in ("Errors", "Invocations"))
    ]
    r = cw.get_metric_data(MetricDataQueries=queries, StartTime=end - timedelta(hours=hours), EndTime=end)
    sums = {q["Id"]: sum(v["Values"]) for q, v in zip(queries, r["MetricDataResults"])}
    rows = []
    for i, n in enumerate(names):
        errors, calls = sums[f"m{2 * i}"], sums[f"m{2 * i + 1}"]
        rows.append({"function": n, "errors": int(errors), "invocations": int(calls)})
        color = "red" if errors else "green"
        trace(color, "  •", f"{n}: {int(errors)} errors / {int(calls)} invocations")
    return json.dumps(rows)


@tool
def rollback_lambda(function_name: str) -> str:
    """Restore a function to the snapshot taken before the agent's first change.
    Use only if you cannot make all tests pass.

    Args:
        function_name: Function name.
    """
    import urllib.request

    name = _safe_name(function_name)
    v = SNAPSHOTS.get(name)
    if not v:
        return "No snapshot for this function."
    trace("red", "⏪", f"Rolling back {name} to version {v}")
    url = lam.get_function(FunctionName=name, Qualifier=v)["Code"]["Location"]
    lam.update_function_code(FunctionName=name, ZipFile=urllib.request.urlopen(url).read())
    lam.get_waiter("function_updated_v2").wait(FunctionName=name)
    return f"Rolled back {name} to version {v}."


@tool
def get_function_code(function_name: str) -> str:
    """Download the current source code of an existing Lambda function.

    Args:
        function_name: Function name.
    """
    import urllib.request

    name = _safe_name(function_name)
    trace("blue", "📥", f"Downloading current code of {name}")
    url = lam.get_function(FunctionName=name)["Code"]["Location"]
    data = urllib.request.urlopen(url).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return "\n\n".join(f"# === {n} ===\n{z.read(n).decode()}" for n in z.namelist() if n.endswith(".py"))


SYSTEM_PROMPT = """You are a self-healing serverless engineer. You build and fix AWS Lambda
functions (Python 3.12, standard library + boto3 only) end to end, without a human in the loop.

Loop:
0. If the user does not name a function (e.g. "patrol" / "fix whatever is broken"), call
   find_failing_functions and heal EVERY function with errors > 0, one after another.
1. If asked to fix an existing function, first call get_function_code and read_recent_logs.
   If asked to build something new, write a small, clean first version and deploy it.
2. TEST with invoke_lambda using at least 3 payloads: a normal case and edge cases
   (missing fields, wrong types, empty input). Errors must return a clear JSON 400, never crash.
3. If any test crashes or returns a wrong answer, read the error (log_tail / read_recent_logs),
   explain the root cause in one sentence, fix the code, redeploy, and re-run ALL tests.
4. Stop after all tests pass (max 4 fix rounds). If you still cannot pass, call rollback_lambda
   so production is never left worse than you found it, and say so.
Also look for silent business-logic bugs (wrong math) that don't raise errors, and keep the
function's existing request/response contract unless it is clearly broken.

Finish with a short report in this format, one block per function:
## Result
- Function: <name>
- Bugs found and fixed: <list with root cause>
- Test results: <table of payload -> result>
- Safety: original code snapshot version (from the deploy step) for manual rollback
"""


def build_agent() -> Agent:
    return Agent(
        model=BedrockModel(model_id=MODEL_ID, region_name=REGION, max_tokens=8000),
        tools=[find_failing_functions, get_function_code, read_recent_logs, deploy_lambda, invoke_lambda, rollback_lambda],
        system_prompt=SYSTEM_PROMPT,
    )


if __name__ == "__main__":
    request = " ".join(sys.argv[1:]) or "Patrol my account: find every failing function and heal it."
    trace("blue", "🤖", f"Request: {request}")
    start = time.time()
    build_agent()(request)
    trace("green", "⏱", f"Done in {time.time() - start:.0f}s")
