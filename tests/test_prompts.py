"""Workflow prompts (a4m.22): every recipe skeleton validates, and the prompts
are listed in every profile."""
from __future__ import annotations

import json
import re

import pytest
from dazpy import recipe as dz_recipe

from test_workflow_profile import _profile_snapshot  # tests/ is on sys.path (rootdir conftest)

from daz_mcp_server import _prompts

PROMPTS = {"daz_portrait", "daz_conversation_coverage", "daz_product_turnaround",
           "daz_author_recipe"}


def _embedded_recipe(text: str) -> dict:
    block = re.search(r"```json\n(.*?)\n```", text, re.S)
    assert block, "prompt has no recipe block"
    return json.loads(block.group(1))


@pytest.mark.parametrize("text", [
    _prompts.daz_portrait(),
    _prompts.daz_portrait("Celia Ward", "D:/out/", "viewport"),
    _prompts.daz_conversation_coverage(),
    _prompts.daz_conversation_coverage("Alice 9", "Bob: G9"),
    _prompts.daz_product_turnaround(),
    _prompts.daz_product_turnaround("Antique Chair", views=8),
    _prompts.daz_product_turnaround("Vase", views=99),
    _prompts.daz_author_recipe("a knight in a forest"),
])
def test_prompt_recipe_validates(text):
    report = dz_recipe.validate_offline(_embedded_recipe(text)).to_dict()
    assert report["ok"], report["errors"]
    assert "daz_recipe_validate" in text and "daz://guide/recipe" in text


def test_turnaround_spaces_views_evenly_and_clamps():
    cams = _prompts.turnaround_recipe("Vase", views=8)["cameras"]
    assert [c["azimuth_deg"] for c in cams.values()] == [i * 45 for i in range(8)]
    assert len(_prompts.turnaround_recipe("Vase", views=1)["cameras"]) == 2
    assert len(_prompts.turnaround_recipe("Vase", views=99)["cameras"]) == 24


def test_portrait_takes_over_a_named_figure():
    actor = _prompts.portrait_recipe("Celia Ward")["actors"]["subject"]
    assert actor["node"] == "Celia Ward" and "asset" not in actor  # a label is not a product name


@pytest.mark.parametrize("profile", ["compact", "desktop", "expert"])
def test_prompts_are_listed_in_every_profile(profile):
    assert PROMPTS <= set(_profile_snapshot(profile)["prompts"])
