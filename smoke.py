"""Quick smoke test with mock Ollama (no live models required)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    env = os.environ.copy()
    env.setdefault("API_KEY", "test-key")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_unit.py", "tests/test_api.py", "-q"],
        cwd=root,
        env=env,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
