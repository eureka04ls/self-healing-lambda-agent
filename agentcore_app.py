"""Amazon Bedrock AgentCore Runtime entrypoint for the Self-Healing Lambda Deployer.

Invoke with payload {"prompt": "..."}; an empty prompt runs patrol mode.
"""
import time

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from self_healing_deployer import build_agent

app = BedrockAgentCoreApp()
DEFAULT = "Patrol my account: find every failing function and heal it."


@app.entrypoint
def invoke(payload, context=None):
    prompt = (payload or {}).get("prompt") or DEFAULT
    start = time.time()
    result = build_agent()(prompt)
    return {"report": str(result), "seconds": round(time.time() - start)}


if __name__ == "__main__":
    app.run()
