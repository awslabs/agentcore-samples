"""Write the guardrail policies in cli/policies/ for one deployed Gateway.

The policies name a specific action, so the service requires them to name a
specific Gateway ARN as well. This script replaces the <GATEWAY_ARN>
placeholder in each template and writes one file per policy.

Usage:
    python3 render_policies.py <gateway-arn> <output-dir>
"""

import pathlib
import re
import sys

PLACEHOLDER = "<GATEWAY_ARN>"
ARN_PATTERN = r"arn:aws[a-z-]*:bedrock-agentcore:[a-z0-9-]+:\d{12}:gateway/[A-Za-z0-9_-]+"


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit("usage: python3 render_policies.py <gateway-arn> <output-dir>")
    arn, out = sys.argv[1], pathlib.Path(sys.argv[2])
    if not re.fullmatch(ARN_PATTERN, arn):
        sys.exit(f"not a Gateway ARN: {arn!r}")

    templates = sorted((pathlib.Path(__file__).parent / "policies").glob("*.cedar"))
    if not templates:
        sys.exit("no policy templates found next to this script")
    out.mkdir(parents=True, exist_ok=True)
    for template in templates:
        text = template.read_text(encoding="utf-8")
        if PLACEHOLDER not in text:
            sys.exit(f"{template.name}: no {PLACEHOLDER} placeholder")
        target = out / template.name
        target.write_text(text.replace(PLACEHOLDER, arn), encoding="utf-8")
        print(target)


if __name__ == "__main__":
    main()
