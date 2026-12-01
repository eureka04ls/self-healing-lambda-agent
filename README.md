# Self-Healing Lambda Deployer

A [Strands Agents](https://strandsagents.com) agent that **patrols your AWS account for failing
Lambda functions and heals them on its own**: it finds them through CloudWatch metrics, reads the
code and the CloudWatch Logs, deploys a fix, and then *proves* the fix by invoking each function
with normal and edge-case payloads. If it can't make the tests pass, it rolls back.

Built in 60 minutes at the re:Invent 2026 Attendee Hackathon (Agent Dash).

It runs **fully serverless and fully hands-off** on Amazon Bedrock AgentCore Runtime:

```
Lambda throws errors ─► CloudWatch alarm ─► EventBridge rule ─► selfheal-trigger (Lambda)
                                                                     │ InvokeAgentRuntime
                                                                     ▼
                                       Self-Healing agent (Strands on AgentCore Runtime)
                                                                     │
                                         diagnose ─► snapshot ─► fix ─► prove ─► report
```

**Demo results**
- Local run: 2 broken functions, 6 planted bugs (2 of them silent logic bugs that never raised an
  error) → all fixed, 12/12 tests passing, **44 s** ([`output/run-patrol.log`](output/run-patrol.log))
- AgentCore Runtime patrol: both functions healed in **40 s** ([`output/run-agentcore.log`](output/run-agentcore.log))
- **Zero-touch:** functions broke at 16:16:44 → alarms fired → EventBridge invoked the agent →
  both functions healed and verified by 16:18:30. **Under 2 minutes from failure to fix, no human involved.**
- **Rollback verified:** a deliberately bad "fix" was deployed, failed, and `rollback_lambda` restored the
  original snapshot, which then passed ([`output/run-rollback-test.log`](output/run-rollback-test.log))
- **Build mode verified:** "Build an API that converts Celsius to Fahrenheit." → created, deployed and
  passed 7 tests (incl. -40°C = -40°F and bad input) in **18 s** ([`output/run-build-new.log`](output/run-build-new.log))

### Screenshots

| Zero-touch healing timeline | CloudWatch alarm: ALARM → healed → OK |
| --- | --- |
| ![timeline](output/screenshots/3-zero-touch-timeline.png) | ![alarm](output/screenshots/4-console-cloudwatch-alarm.png) |

![incident report](output/screenshots/2-incident-report.png)

More: [agent trace](output/screenshots/1-patrol-and-test.png) · [EventBridge rule](output/screenshots/5-console-eventbridge-rule.png)

## The loop

```
 "Patrol my account"
        │
        ▼
 find_failing_functions ── CloudWatch metrics (Errors / Invocations)
        │  for each failing function
        ▼
 get_function_code + read_recent_logs ── CloudWatch Logs stack traces
        │
        ▼
 deploy_lambda (fix) ── first snapshots the original code as a Lambda version
        │
        ▼
 invoke_lambda × N  (normal + edge cases, run in parallel)
        │
   any failure? ── yes ──► read log tail ──► fix ──► redeploy  (max 4 rounds)
        │                                         └─ still failing ──► rollback_lambda
        no
        ▼
 report: bugs, root causes, test table, snapshot version
```

## AWS services

| Service | Role |
| --- | --- |
| Amazon Bedrock AgentCore Runtime | Serverless host for the Strands agent (`agentcore_app.py`) |
| Amazon Bedrock (Claude Opus 4.6) | The agent's reasoning model, via Strands `BedrockModel` |
| Amazon EventBridge | Routes CloudWatch alarm state changes to the trigger |
| AWS Lambda (`selfheal-trigger`) | Tiny bridge that calls `InvokeAgentRuntime` |
| AWS Lambda | The target the agent deploys, invokes, versions and repairs |
| Amazon CloudWatch Metrics | How the agent discovers which functions are failing |
| Amazon CloudWatch Logs | Where the agent reads stack traces |
| AWS IAM | Execution role created automatically for new functions |

## Tools (all plain boto3 wrapped with Strands `@tool`)

| Tool | What it does |
| --- | --- |
| `find_failing_functions` | Errors/Invocations per function from CloudWatch metrics |
| `get_function_code` | Downloads the deployed source |
| `read_recent_logs` | Pulls ERROR / Traceback lines from CloudWatch Logs |
| `deploy_lambda` | Creates or updates a function; snapshots the original as a version first |
| `invoke_lambda` | Runs a test payload, returns response + log tail |
| `rollback_lambda` | Restores the pre-fix snapshot if the agent can't pass its tests |

## Guardrails

- The agent can only touch functions named `agentdash-*`.
- Original code is always preserved as a published Lambda version before the first change.
- Max 4 fix rounds, then automatic rollback.

## Run it

Requirements: Python 3.10+, AWS credentials with Bedrock model access in `us-west-2`.

```bash
pip install -r requirements.txt

# 1. Deploy two deliberately broken functions and trigger real crashes
python demo/seed_broken.py
#    (wait ~1-2 minutes for CloudWatch metrics)

# 2. Patrol mode: find and heal everything that's broken
python self_healing_deployer.py

# Or target one function / build a new one with the same loop
python self_healing_deployer.py "My Lambda function order-total is crashing in production. Fix it."
python self_healing_deployer.py "Build an API that converts Celsius to Fahrenheit."
```

## Deploy to AgentCore + wire up auto-heal

```bash
pip install bedrock-agentcore-starter-toolkit   # needs uv on PATH for direct code deploy
agentcore configure -e agentcore_app.py -n selfhealing_deployer -r us-west-2 \
  -dt direct_code_deploy -rt PYTHON_3_12 -rf requirements.txt -dm -ni
agentcore launch
# give the runtime's execution role the permissions in infra/agentcore-role-policy.json
agentcore invoke '{"prompt": ""}'            # patrol mode, on AgentCore

python infra/setup_autoheal.py <agent_runtime_arn>   # alarms + EventBridge + trigger Lambda
```

## Reuse the pattern

Swap the target (ECS service, Step Functions, Glue job) and keep the same
*discover → diagnose → snapshot → fix → prove → rollback* loop, with the same
alarm → EventBridge → AgentCore wiring.

## Cleanup

```bash
agentcore destroy
aws lambda delete-function --function-name agentdash-order-total
aws lambda delete-function --function-name agentdash-welcome-message
aws lambda delete-function --function-name selfheal-trigger
aws lambda delete-function --function-name agentdash-rollback-test
aws lambda delete-function --function-name agentdash-celsius-to-fahrenheit
aws cloudwatch delete-alarms --alarm-names agentdash-errors-agentdash-order-total agentdash-errors-agentdash-welcome-message
aws events remove-targets --rule agentdash-alarm-to-selfheal --ids selfheal
aws events delete-rule --name agentdash-alarm-to-selfheal
```
