"""Root pytest configuration.

The scripts, the dataset generator, and the Lambda handler are run as files, not
installed, so make them importable by their module names. The Node.js packages contain
no Python tests.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for folder in ("scripts", "data", "infra/functions/demo_user_password"):
    path = str(ROOT / folder)
    if path not in sys.path:
        sys.path.insert(0, path)

collect_ignore = ["backend", "frontend", "infra/node_modules", "infra/cdk.out"]
