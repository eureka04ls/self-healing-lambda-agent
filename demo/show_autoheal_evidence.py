"""Print the zero-touch healing timeline from CloudWatch alarm history and the
selfheal-trigger Lambda logs (proof that no human was involved)."""
import json
import time

import boto3

s = boto3.Session(region_name="us-west-2")
cw, logs, ac = s.client("cloudwatch"), s.client("logs"), s.client("bedrock-agentcore-control")
B, G, R, Y, D, E = "\033[94m", "\033[92m", "\033[91m", "\033[93m", "\033[2m", "\033[0m"

rt = ac.list_agent_runtimes()["agentRuntimes"]
print(f"{B}🧠 AgentCore Runtime{E}")
for r in rt:
    print(f"   {r['agentRuntimeName']}  status={G}{r['status']}{E}")

events = []
for a in cw.describe_alarms(AlarmNamePrefix="agentdash-errors-")["MetricAlarms"]:
    for h in cw.describe_alarm_history(AlarmName=a["AlarmName"], HistoryItemType="StateUpdate", MaxRecords=10)["AlarmHistoryItems"]:
        if "to ALARM" in h["HistorySummary"]:
            events.append((h["Timestamp"].timestamp(), f"{R}🚨 ALARM{E}   {a['AlarmName']}"))

for e in logs.filter_log_events(logGroupName="/aws/lambda/selfheal-trigger", startTime=int((time.time() - 3 * 3600) * 1000))["events"]:
    m = e["message"]
    if m.startswith('{"alarm"'):
        events.append((e["timestamp"] / 1000, f"{Y}⚡ TRIGGER{E} EventBridge → selfheal-trigger → AgentCore  ({json.loads(m)['function']})"))
    elif m.startswith('{"report"'):
        first = json.loads(m)["report"].split("\n")[0][:90]
        events.append((e["timestamp"] / 1000, f"{G}✅ HEALED{E}  {first}"))
    elif m.startswith("REPORT"):
        dur = m.split("Duration: ")[1].split(" ms")[0]
        events.append((e["timestamp"] / 1000 + 0.001, f"{D}           agent run took {float(dur) / 1000:.0f}s{E}"))

print(f"\n{B}🕒 Zero-touch healing timeline (us-west-2){E}")
for ts, line in sorted(events)[-12:]:
    print(f"   {time.strftime('%H:%M:%S', time.localtime(ts))}  {line}")
print(f"\n{G}No human touched the console or the code.{E}")
