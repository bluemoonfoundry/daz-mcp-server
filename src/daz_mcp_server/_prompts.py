"""MCP prompts for common DAZ Studio workflows.

Each prompt is a starting message: the steps, the tools to use, and a scene
recipe skeleton built from the arguments. Recipes work in every profile (the
compact profile is recipe-first), so the skeletons are the main path; the
expert alternatives are named where a detailed tool does more.
``tests/test_prompts.py`` validates every skeleton against the recipe schema.
"""
from __future__ import annotations

import json
import re
from typing import Any

from ._mcp import mcp

_LOOP = (
    "Loop: daz_recipe_validate -> fix every error (an ambiguous `find` lists "
    "candidates in `allowed`; pin one) -> daz_recipe_plan -> daz_recipe_apply -> "
    "daz_preview to look at it -> daz_recipe_render. Edit the recipe and apply "
    "again to iterate; apply only touches nodes the recipe created. Read "
    "daz://guide/recipe for the format and daz://recipe/schema for every field."
)


def _key(text: str, fallback: str) -> str:
    """A recipe key (letters, digits, _ and -) derived from *text*."""
    key = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:64]
    return key or fallback


def _out(output_dir: str, name: str) -> str:
    return f"{output_dir.rstrip('/')}/{name}.png"


def _actor(figure: str) -> dict[str, Any]:
    """Take over the named figure already in the scene, else load a base figure.

    A Scene-pane label ("Celia Ward") is usually not a product name, so a
    ``find`` on it would fail even when the figure is loaded: use ``node``
    alone, and let the steps say to add an ``asset`` if it isn't there.
    """
    if figure:
        return {"node": figure}
    return {"asset": {"find": "Genesis 9", "type": "figure"}}


def _message(intro: str, steps: list[str], recipe: dict[str, Any]) -> str:
    numbered = "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
    return (f"{intro}\n\n{numbered}\n\n{_LOOP}\n\nStart from this recipe:\n\n"
            f"```json\n{json.dumps(recipe, indent=2)}\n```")


def portrait_recipe(figure: str = "", output_dir: str = "C:/renders/portrait",
                    engine: str = "iray") -> dict[str, Any]:
    """Recipe skeleton for the portrait prompt."""
    return {
        "recipe_version": 2, "id": f"portrait-{_key(figure, 'figure')}",
        "actors": {"subject": {**_actor(figure), "position": [0, 0, 0]}},
        "lighting": {"rigs": {"main": {"type": "three_point", "target": "subject",
                                       "light_type": "spot"}}},
        "cameras": {
            "close_up": {"frame": "subject", "shot_type": "close_up", "azimuth_deg": 20,
                         "focal_length": 85},
            "medium": {"frame": "subject", "shot_type": "medium", "focal_length": 65},
        },
        "shots": [{"id": "close_up", "camera": "close_up",
                   "output": _out(output_dir, "close_up")},
                  {"id": "medium", "camera": "medium", "output": _out(output_dir, "medium")}],
        "render": {"engine": engine, "resolution": [1080, 1350]},
    }


@mcp.prompt(name="daz_portrait")
def daz_portrait(figure: str = "", output_dir: str = "C:/renders/portrait",
                 engine: str = "iray") -> str:
    """Set up and render a lit portrait of one figure (close-up and medium shot)."""
    who = f"the figure '{figure}'" if figure else "a figure"
    return _message(
        f"Set up and render a portrait of {who} in DAZ Studio.",
        ["daz_inspect_scene to see what is loaded. `node` takes over a figure "
         "already in the scene by its label; if it isn't loaded, add an `asset` "
         "(`{\"find\": \"<product name>\"}`) to load it.",
         "Add a pose or expression preset under the actor's `presets` if the user "
         "wants one (find it the same way).",
         "Shape the light with the rig's key/fill/rim overrides; move the cameras "
         "with azimuth_deg / elevation_deg rather than raw positions.",
         "First iteration: render with engine 'viewport' to check framing fast, "
         "then switch to the requested engine."],
        portrait_recipe(figure, output_dir, engine))


def conversation_recipe(character_a: str = "", character_b: str = "",
                        output_dir: str = "C:/renders/conversation") -> dict[str, Any]:
    """Recipe skeleton for the conversation coverage prompt."""
    return {
        "recipe_version": 2,
        "id": f"conversation-{_key(character_a, 'a')}-{_key(character_b, 'b')}",
        "actors": {"a": {**_actor(character_a), "position": [-60, 0, 0], "facing": "b"},
                   "b": {**_actor(character_b), "position": [60, 0, 0], "facing": "a"}},
        "lighting": {"rigs": {"key_a": {"type": "three_point", "target": "a"}}},
        "cameras": {
            "master": {"frame": ["a", "b"], "shot_type": "medium_wide"},
            "single_a": {"frame": "a", "shot_type": "medium_close_up", "azimuth_deg": 35},
            "single_b": {"frame": "b", "shot_type": "medium_close_up", "azimuth_deg": -35},
        },
        "shots": [{"id": name, "camera": name, "output": _out(output_dir, name)}
                  for name in ("master", "single_a", "single_b")],
        "render": {"engine": "iray", "resolution": [1920, 1080]},
    }


@mcp.prompt(name="daz_conversation_coverage")
def daz_conversation_coverage(character_a: str = "", character_b: str = "",
                              output_dir: str = "C:/renders/conversation") -> str:
    """Stage two characters facing each other and cover the scene: master and two singles."""
    return _message(
        "Stage a two-character conversation and render standard coverage: a master "
        "two-shot and a single on each character.",
        ["daz_inspect_scene: `node` takes over a loaded figure by its label; give "
         "any figure that isn't loaded an `asset` with a `find` on its product name.",
         "Keep both singles on the same side of the line between the characters "
         "(opposite azimuth signs, as in the skeleton) so screen direction holds.",
         "Expression presets go under each actor's `presets`.",
         "With the cinematic tools (DAZ_MCP_PROFILE=expert or ...,cinematic), "
         "daz_cover_conversation adds over-the-shoulder shots and checks the "
         "180-degree rule."],
        conversation_recipe(character_a, character_b, output_dir))


def turnaround_recipe(product: str = "", views: int = 4,
                      output_dir: str = "C:/renders/turnaround") -> dict[str, Any]:
    """Recipe skeleton for the product turnaround prompt."""
    views = max(2, min(int(views), 24))
    cameras = {f"view_{i * 360 // views:03d}": {"frame": "product", "shot_type": "full_body",
                                                "azimuth_deg": i * 360 / views,
                                                "elevation_deg": 15}
               for i in range(views)}
    product_asset = {"find": product} if product else {"find": "replace with the product"}
    return {
        "recipe_version": 2, "id": f"turnaround-{_key(product, 'product')}",
        "props": {"product": {"asset": product_asset, "position": [0, 0, 0]}},
        "lighting": {"rigs": {"studio": {"type": "three_point", "target": "product"}}},
        "cameras": cameras,
        "shots": [{"id": name, "camera": name, "output": _out(output_dir, name)}
                  for name in cameras],
        "render": {"engine": "iray", "resolution": [1600, 1600]},
    }


@mcp.prompt(name="daz_product_turnaround")
def daz_product_turnaround(product: str = "", views: int = 4,
                           output_dir: str = "C:/renders/turnaround") -> str:
    """Render a prop from evenly spaced angles around it (2-24 views)."""
    return _message(
        f"Render a {views}-view turnaround of {product or 'a product'} in DAZ Studio.",
        ["Resolve the prop: its `find` reference must match one asset; pin the "
         "path from the `allowed` candidates if it is ambiguous.",
         "Every camera frames the prop at the same distance and elevation; only "
         "azimuth_deg changes, so the renders line up as a turntable.",
         "Set shots[].render.resolution per shot if some views need a crop."],
        turnaround_recipe(product, views, output_dir))


def recipe_skeleton() -> dict[str, Any]:
    """Minimal valid recipe for the authoring prompt."""
    return {
        "recipe_version": 2, "id": "my-scene",
        "actors": {"hero": {"asset": {"find": "Genesis 9", "type": "figure"},
                            "position": [0, 0, 0]}},
        "lighting": {"rigs": {"main": {"type": "three_point", "target": "hero"}}},
        "cameras": {"main": {"frame": "hero", "shot_type": "full_body"}},
        "shots": [{"id": "main", "camera": "main", "output": "C:/renders/my-scene/main.png"}],
        "render": {"engine": "viewport", "resolution": [960, 540]},
    }


@mcp.prompt(name="daz_author_recipe")
def daz_author_recipe(description: str = "") -> str:
    """Turn a scene description into a scene recipe and render it."""
    what = f": {description}" if description else ""
    return _message(
        f"Build this scene in DAZ Studio as a scene recipe{what}.",
        ["Read daz://guide/recipe, then daz://recipe/schema for the fields you need.",
         "List every figure and prop as an actor or prop with a `find` reference "
         "(daz://guide/recipe 'Finding assets'); put shared assets under `assets`.",
         "Place actors with `position` and `facing`; light with `three_point` rigs "
         "or explicit `lights`; frame cameras on actor/prop keys with `shot_type`.",
         "Render with engine 'viewport' until the layout is right, then 'iray'.",
         "Keep the recipe: re-applying it after edits is how you iterate, and "
         "daz_recipe_observe shows what the user changed by hand."],
        recipe_skeleton())
