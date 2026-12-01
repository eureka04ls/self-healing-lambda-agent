"""Deploy two deliberately broken functions and trigger real failures,
so CloudWatch metrics and logs contain errors for the agent to find."""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from self_healing_deployer import deploy_lambda, invoke_lambda  # noqa: E402

here = pathlib.Path(__file__).parent
broken = {
    "order-total": ("broken_function.py", {"items": [{"price": 10, "qty": 2}]}),
    "welcome-message": ("broken_function_2.py", {"name": "maria", "age": 31}),
}
for name, (file, payload) in broken.items():
    print(deploy_lambda(function_name=name, code=(here / file).read_text()))
    for _ in range(3):  # a few real production-like failures
        invoke_lambda(function_name=name, payload=json.dumps(payload))
print("\nSeeded. CloudWatch metrics may take ~1-2 minutes to show the errors.")
