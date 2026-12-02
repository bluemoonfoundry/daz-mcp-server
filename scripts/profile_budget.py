"""Measure how much tool-list context each MCP profile costs.

Usage:
    uv run python scripts/profile_budget.py            # every profile and domain
    uv run python scripts/profile_budget.py expert -v  # one profile, biggest tools

Size is the JSON of each tool as MCP clients receive it (name, description,
input schema, annotations); tokens are estimated as characters / 4.
``tests/test_profile_budget.py`` holds the budgets CI enforces.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

_MEASURE = """
import asyncio, json
from daz_mcp_server.server import mcp
async def main():
    tools = await mcp.list_tools(run_middleware=False)
    print(json.dumps({t.name: len(json.dumps(t.to_mcp_tool().model_dump(exclude_none=True)))
                      for t in tools}))
asyncio.run(main())
"""


def measure(profile: str) -> dict[str, int]:
    """Serialized size of every tool visible in *profile*, by tool name."""
    env = {**os.environ, "DAZ_MCP_PROFILE": profile}
    out = subprocess.run([sys.executable, "-c", _MEASURE], check=True,
                         capture_output=True, text=True, env=env).stdout
    return json.loads(out)


def _line(profile: str, sizes: dict[str, int]) -> str:
    total = sum(sizes.values())
    return f"{profile:<24} {len(sizes):>4} tools {total:>8,} chars ~{total // 4:>7,} tokens"


def main(argv: list[str]) -> None:
    """Print the budget table (or one profile's biggest tools with -v)."""
    from daz_mcp_server._profile import DOMAINS  # pylint: disable=import-outside-toplevel

    verbose = "-v" in argv
    profiles = [a for a in argv if a != "-v"] or (
        ["compact", "desktop", "expert"] + [f"compact,{d}" for d in DOMAINS])
    for profile in profiles:
        sizes = measure(profile)
        print(_line(profile, sizes))
        if verbose:
            for name, size in sorted(sizes.items(), key=lambda kv: -kv[1])[:20]:
                print(f"    {size:>7,}  {name}")


if __name__ == "__main__":
    main(sys.argv[1:])
