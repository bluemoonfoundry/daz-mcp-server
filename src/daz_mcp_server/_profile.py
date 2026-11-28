"""Select the model-facing MCP component profile.

``DAZ_MCP_PROFILE`` is one of ``compact`` (default), ``desktop`` or ``expert``,
optionally followed by tool domains to add: ``desktop,render,camera`` is the
desktop profile plus the render and camera/light tools. Domains alone imply
``compact`` (``render,camera``). ``expert`` already has every domain.
"""
from __future__ import annotations

import importlib
import inspect
import os
import pkgutil

from fastmcp import FastMCP


PROFILE_ENV = "DAZ_MCP_PROFILE"
DEFAULT_PROFILE = "compact"
VALID_PROFILES = {"compact", "desktop", "expert"}

# Tags that make a tool visible in each restricted profile. ``desktop`` is
# additive: every compact tool plus direct script authoring (inline execution,
# inline jobs, writing .dsa files on the DAZ Studio machine) and read-only scene
# tools, for clients such as Claude Desktop that cannot write files on the DAZ
# host themselves.
PROFILE_TAGS = {
    "compact": {"default"},
    "desktop": {"default", "desktop"},
}

# Tool domains a restricted profile can add, by the tools/ modules they cover.
# Every expert tool belongs to one (tests/test_workflow_profile.py checks it);
# workflow and recipe tools are the compact profile itself.
DOMAINS: dict[str, tuple[str, ...]] = {
    "scene": ("scene", "transform", "spatial"),
    "figure": ("figure", "morph"),
    "camera": ("camera_light",),
    "render": ("render",),
    "animation": ("animation",),
    "cinematic": ("cinematic_camera", "cinematic_performance", "cinematic_look", "node_config"),
    "materials": ("material",),
    "wardrobe": ("wardrobe", "hair", "shell"),
    "content": ("content",),
    "scripting": ("utility",),
}


def domain_tool_names(domain: str) -> set[str]:
    """Names of the tool functions defined in *domain*'s modules."""
    names: set[str] = set()
    for module_name in DOMAINS[domain]:
        module = importlib.import_module(f"daz_mcp_server.tools.{module_name}")
        names.update(
            name for name, value in vars(module).items()
            if name.startswith("daz_") and inspect.iscoroutinefunction(value)
            and value.__module__ == module.__name__
        )
    return names


def _tool_modules():
    import daz_mcp_server.tools as tools_pkg  # pylint: disable=import-outside-toplevel
    for info in pkgutil.iter_modules(tools_pkg.__path__):
        yield importlib.import_module(f"{tools_pkg.__name__}.{info.name}")


def tagged_tool_names(tag: str) -> list[str]:
    """Sorted names of the registered tools carrying *tag* (e.g. ``default``)."""
    names = set()
    for module in _tool_modules():
        for name, value in vars(module).items():
            meta = getattr(value, "__fastmcp__", None)
            if (name.startswith("daz_") and getattr(meta, "type", None) == "tool"
                    and getattr(value, "__module__", None) == module.__name__
                    and tag in (getattr(meta, "tags", None) or ())):
                names.add(meta.name or name)
    return sorted(names)


def parse_profile(value: str) -> tuple[str, list[str]]:
    """Split a ``DAZ_MCP_PROFILE`` value into its base profile and domains."""
    parts = [p.strip().lower() for p in value.replace("+", ",").split(",") if p.strip()]
    base = parts[0] if parts and parts[0] in VALID_PROFILES else DEFAULT_PROFILE
    domains = parts[1:] if parts and parts[0] in VALID_PROFILES else parts
    unknown = [d for d in domains if d not in DOMAINS]
    if not parts or unknown:
        choices = ", ".join(sorted(VALID_PROFILES))
        raise RuntimeError(
            f"{PROFILE_ENV} must be one of: {choices}, optionally followed by domains "
            f"({', '.join(DOMAINS)}), e.g. 'desktop,render'; got {value!r}"
        )
    return base, domains


def configure_profile(server: FastMCP) -> str:
    """Apply the configured tool visibility profile and return its name."""
    base, domains = parse_profile(os.getenv(PROFILE_ENV, DEFAULT_PROFILE))
    if base in PROFILE_TAGS:
        server.enable(tags=PROFILE_TAGS[base], components={"tool"}, only=True)
        if domains:
            names = set().union(*(domain_tool_names(d) for d in domains))
            server.enable(names=names, components={"tool"})
        # ``only=True`` begins with a global deny transform. Static guidance
        # (resources and workflow prompts) is intentionally available in every
        # profile and does not consume tool selection context, so re-enable it
        # after the tool allowlist.
        server.enable(components={"resource", "template", "prompt"})
    return ",".join([base, *domains]) if base != "expert" else base
