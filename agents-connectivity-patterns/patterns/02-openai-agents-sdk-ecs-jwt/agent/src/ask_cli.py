"""Ask one question from inside the container and print the result as JSON.

Used by the end-to-end checks: `docker run ... ask_cli.py "<question>"` locally, and
ECS Exec on the running task.
"""

from __future__ import annotations

import asyncio
import json
import sys

from kb_agent import Settings, ask


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print('Usage: ask_cli.py "<question>"', file=sys.stderr)
        return 2
    try:
        result = asyncio.run(ask(argv[0], Settings.from_env()))
    except Exception as error:
        print(json.dumps({"error": f"{type(error).__name__}: {error}"}))
        return 1
    print(json.dumps(result.to_dict()))
    return 0 if result.grounded else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
