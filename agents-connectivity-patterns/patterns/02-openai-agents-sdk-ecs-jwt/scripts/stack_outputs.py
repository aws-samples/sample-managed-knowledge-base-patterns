"""Flatten `cdk deploy --outputs-file` output into build/stack-outputs.json (non-secret)."""

from __future__ import annotations

import os
import sys

from pattern import BUILD_DIR, STACK_OUTPUTS_PATH, read_json, write_json


def main() -> int:
    raw = read_json(BUILD_DIR / "cdk-outputs.json")
    stack = os.environ["STACK_NAME"]
    if stack not in raw:
        print(f"ERROR: no outputs for stack {stack}", file=sys.stderr)
        return 1
    outputs = dict(sorted(raw[stack].items()))
    outputs["StackName"] = stack
    write_json(STACK_OUTPUTS_PATH, outputs)
    (BUILD_DIR / "cdk-outputs.json").unlink()
    print(f"Wrote build/stack-outputs.json ({len(outputs)} values)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
