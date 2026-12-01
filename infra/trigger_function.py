"""Tiny trigger Lambda: CloudWatch alarm -> EventBridge -> this -> AgentCore Runtime.

It forwards the alarming function's name to the self-healing agent and logs the report.
"""
import json
import os
import uuid

import boto3

client = boto3.client("bedrock-agentcore")


def lambda_handler(event, context):
    detail = event.get("detail", {})
    alarm = detail.get("alarmName", "")
    fn = alarm.replace("agentdash-errors-", "", 1)
    prompt = (
        f"CloudWatch alarm '{alarm}' fired: Lambda function {fn} is failing in production. "
        "Diagnose it, fix it, and prove it works."
    )
    print(json.dumps({"alarm": alarm, "function": fn}))
    r = client.invoke_agent_runtime(
        agentRuntimeArn=os.environ["AGENT_RUNTIME_ARN"],
        runtimeSessionId=f"autoheal-{fn}-{uuid.uuid4()}",
        payload=json.dumps({"prompt": prompt}).encode(),
    )
    body = r["response"].read().decode()
    print(body)
    return {"function": fn, "agent_response": body[:2000]}
