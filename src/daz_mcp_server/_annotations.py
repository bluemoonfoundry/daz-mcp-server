"""MCP tool annotations: what a tool does to DAZ Studio, for client approval UIs.

Every tool declares one of these via ``@mcp.tool(annotations=...)``
(``tests/test_tool_annotations.py`` checks it). They are hints: clients use
them to auto-approve reads and to warn before destructive calls.

- ``READ_ONLY``: reads the scene, the server or local metadata; changes
  nothing a user would notice (``daz_preview`` renders a throwaway temp file).
- ``EDIT``: sets values in the scene (properties, poses, cameras, render
  settings). Calling it again with the same arguments leaves the same state,
  and Studio can undo it.
- ``CREATE``: adds to the scene or starts work (new nodes, keyframes,
  checkpoints, renders, simulations). Each call adds again.
- ``DESTRUCTIVE``: can lose work: deletes nodes or keys, replaces the scene,
  overwrites a file on disk, converts or bakes irreversibly, or runs arbitrary
  DazScript.

``openWorldHint`` is false throughout: the tools talk only to the local
DAZ Studio and the optional local content browser.
"""
from __future__ import annotations

from mcp.types import ToolAnnotations

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
EDIT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True,
                       openWorldHint=False)
CREATE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False,
                         openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False,
                              openWorldHint=False)
