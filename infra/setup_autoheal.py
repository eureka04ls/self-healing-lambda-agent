"""Wire up fully automatic healing:

  Lambda errors -> CloudWatch alarm (per agentdash- function)
                -> EventBridge rule (alarm state = ALARM)
                -> selfheal-trigger Lambda
                -> Self-Healing agent on Amazon Bedrock AgentCore Runtime

Usage: python infra/setup_autoheal.py <agent_runtime_arn>
"""
import io
import json
import pathlib
import sys
import time
import zipfile

import boto3

REGION = "us-west-2"
TRIGGER = "selfheal-trigger"
ROLE = "selfheal-trigger-role"
RULE = "agentdash-alarm-to-selfheal"

s = boto3.Session(region_name=REGION)
iam, lam, cw, ev = s.client("iam"), s.client("lambda"), s.client("cloudwatch"), s.client("events")
account = s.client("sts").get_caller_identity()["Account"]
agent_arn = sys.argv[1]

# 1. trigger Lambda role
trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
try:
    role_arn = iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
    iam.attach_role_policy(RoleName=ROLE, PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole")
    time.sleep(10)
except iam.exceptions.EntityAlreadyExistsException:
    role_arn = iam.get_role(RoleName=ROLE)["Role"]["Arn"]
iam.put_role_policy(RoleName=ROLE, PolicyName="invoke-agentcore", PolicyDocument=json.dumps({
    "Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Action": "bedrock-agentcore:InvokeAgentRuntime", "Resource": [agent_arn, agent_arn + "/*"]}],
}))

# 2. trigger Lambda
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("lambda_function.py", (pathlib.Path(__file__).parent / "trigger_function.py").read_text())
cfg = dict(Runtime="python3.12", Handler="lambda_function.lambda_handler", Timeout=600, MemorySize=256,
           Environment={"Variables": {"AGENT_RUNTIME_ARN": agent_arn}})
try:
    for _ in range(6):
        try:
            fn_arn = lam.create_function(FunctionName=TRIGGER, Role=role_arn, Code={"ZipFile": buf.getvalue()}, **cfg)["FunctionArn"]
            break
        except lam.exceptions.InvalidParameterValueException:
            time.sleep(5)
except lam.exceptions.ResourceConflictException:
    lam.update_function_code(FunctionName=TRIGGER, ZipFile=buf.getvalue())
    lam.get_waiter("function_updated_v2").wait(FunctionName=TRIGGER)
    lam.update_function_configuration(FunctionName=TRIGGER, Role=role_arn, **cfg)
    fn_arn = lam.get_function(FunctionName=TRIGGER)["Configuration"]["FunctionArn"]
print("trigger:", fn_arn)

# 3. one alarm per agentdash- function
names = [f["FunctionName"] for p in lam.get_paginator("list_functions").paginate() for f in p["Functions"] if f["FunctionName"].startswith("agentdash-")]
for n in names:
    cw.put_metric_alarm(
        AlarmName=f"agentdash-errors-{n}", Namespace="AWS/Lambda", MetricName="Errors",
        Dimensions=[{"Name": "FunctionName", "Value": n}], Statistic="Sum", Period=60,
        EvaluationPeriods=1, Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",
        TreatMissingData="notBreaching",
    )
    print("alarm:", n)

# 4. EventBridge rule: alarm -> ALARM state -> trigger
pattern = {"source": ["aws.cloudwatch"], "detail-type": ["CloudWatch Alarm State Change"],
           "detail": {"alarmName": [{"prefix": "agentdash-errors-"}], "state": {"value": ["ALARM"]}}}
rule_arn = ev.put_rule(Name=RULE, EventPattern=json.dumps(pattern), State="ENABLED")["RuleArn"]
ev.put_targets(Rule=RULE, Targets=[{"Id": "selfheal", "Arn": fn_arn}])
try:
    lam.add_permission(FunctionName=TRIGGER, StatementId="eventbridge", Action="lambda:InvokeFunction",
                       Principal="events.amazonaws.com", SourceArn=rule_arn)
except lam.exceptions.ResourceConflictException:
    pass
print("rule:", rule_arn, "\nAuto-heal wired up.")
