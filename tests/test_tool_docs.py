"""docs/tools.md is generated from the registered tools and must be current (a4m.26)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_tool_reference_is_up_to_date():
    # A subprocess: the generator imports the tools package fresh, and other
    # tests may have changed the shared FastMCP instance's visibility.
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_tool_docs.py"), "--check"],
        capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
