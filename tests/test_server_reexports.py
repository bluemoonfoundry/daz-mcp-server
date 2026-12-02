"""daz_mcp_server.server re-exports every registered tool function (a4m.19)."""
from __future__ import annotations

import json
import subprocess
import sys

# Importing server applies the tool profile to the shared FastMCP instance, so
# check in a subprocess to keep other tests' view of ``mcp`` untouched.
_CODE = """
import json
from daz_mcp_server import server
from daz_mcp_server._profile import _tool_modules
missing = []
for module in _tool_modules():
    for name, value in vars(module).items():
        meta = getattr(value, "__fastmcp__", None)
        if (name.startswith("daz_") and getattr(meta, "type", None) == "tool"
                and getattr(value, "__module__", None) == module.__name__
                and getattr(server, name, None) is not value):
            missing.append(f"{module.__name__}.{name}")
print(json.dumps(missing))
"""


def test_server_reexports_every_tool():
    result = subprocess.run([sys.executable, "-c", _CODE], check=True,
                            capture_output=True, text=True)
    assert json.loads(result.stdout) == []
