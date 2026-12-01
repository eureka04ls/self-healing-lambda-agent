# Self-Healing Lambda Deployer

## What I built and the problem it solves

When a Lambda function breaks in production, someone gets paged, opens the code, digs through
CloudWatch Logs, guesses the root cause, patches it, redeploys, and tests it by hand.
**Self-Healing Lambda Deployer** is a Strands agent, hosted on Amazon Bedrock AgentCore Runtime,
that does that entire on-call loop by itself — and it's triggered automatically the moment
something breaks.

```
Lambda errors → CloudWatch alarm → EventBridge → trigger Lambda → Strands agent on AgentCore Runtime
                                                                    ↓
                                    diagnose → snapshot → fix → prove → report
```

For each failing function, the agent:

1. Downloads the code and reads the stack traces in CloudWatch Logs
2. Snapshots the original code as a Lambda version (safety net), then deploys a fix
3. Proves the fix by invoking the function with normal **and** edge-case payloads
4. If anything still fails, reads the log tail, fixes again, and re-runs every test —
   and if it can't win in 4 rounds, it rolls back so production is never left worse
5. Ends with an incident report: bugs, root causes, test table, snapshot version

It can also be run on demand in "patrol mode", where it scans CloudWatch metrics for every
failing function and heals them all.

**Demo results**
- **Zero-touch:** two functions broke at 16:16:44 → alarms fired → EventBridge invoked the agent
  on AgentCore → both functions fixed and verified by 16:18:30. **Under 2 minutes from failure to
  fix, no human involved.**
- 6 planted bugs, all fixed. Two of them never threw an error at all — a 10% coupon subtracted
  as $0.10, and `is_vip: "false"` granting VIP access. The agent caught them because it is
  told to *prove* correctness, not just stop the crash.
- Patrol mode: 12/12 tests passing in 44 seconds locally, 40 seconds on AgentCore Runtime.
- Safety net verified: a deliberately bad fix was deployed, failed its test, and was rolled back
  to the original snapshot automatically.
- Same loop builds new APIs too: "Build an API that converts Celsius to Fahrenheit" → deployed and
  passed 7 tests in 18 seconds.

## How I built it

- **Strands Agents** (Python) with six custom `@tool`s, each a thin boto3 wrapper:
  `find_failing_functions`, `get_function_code`, `read_recent_logs`,
  `deploy_lambda`, `invoke_lambda`, `rollback_lambda`
- **Amazon Bedrock AgentCore Runtime** — serverless host for the agent (direct code deploy, no containers)
- **Amazon Bedrock** — Claude Opus 4.6 as the reasoning model
- **Amazon CloudWatch** — alarms detect failures; metrics drive patrol mode; Logs hold the stack traces
- **Amazon EventBridge** — routes alarm state changes to the trigger
- **AWS Lambda** — both the thing being healed and the tiny trigger that calls `InvokeAgentRuntime`
- **AWS IAM** — the agent's role is scoped to `agentdash-*` functions only

Guardrails: least-privilege IAM, a function-name prefix the agent can't escape, a snapshot
before every first change, and a 4-round cap followed by automatic rollback.

## What I learned / what I'd build next

**Learned:** the valuable part isn't the agent writing code — it's the agent *proving* its code.
Putting edge-case testing inside the loop is what turned "the crash is gone" into "the function
is correct", and it's what surfaced the silent business-logic bugs. Also: moving from a laptop
script to AgentCore Runtime plus an EventBridge trigger took minutes, and that's what turned a
helpful tool into an autonomous on-call engineer.

**Next:** have the agent open a pull request for human approval instead of deploying straight to
production, and post the incident report to Slack.

## Code

GitHub: https://github.com/eureka04ls/self-healing-lambda-agent
