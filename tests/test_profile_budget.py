"""Context budgets for the tool list each profile sends to the model.

Raise a budget only deliberately: every character here is paid on every
request by every client using that profile. Measure with
``uv run python scripts/profile_budget.py``.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).parents[1] / "scripts" / "profile_budget.py"
_spec = importlib.util.spec_from_file_location("profile_budget", _SCRIPT)
profile_budget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(profile_budget)

# Serialized characters (about 4 per token).
BUDGETS = {
    "compact": 18_000,
    "desktop": 34_000,
    # 262,000 before the BlackByteDE fork harvest (daz-mcp-server-949), which adds
    # expert-only tools; set from its measured size, with a little headroom.
    # 274,500 before daz_get_dialog / daz_respond_to_dialog (daz-mcp-server-dhu.1).
    # 277,000 before the dhu.18 presets, dhu.19 head_weight on both look-at tools,
    # dhu.17 render canvases and dhu.15 video packaging (daz_encode_frames).
    # 281,000 before the dhu.11 crowd tools (daz_populate_crowd, daz_orient_crowd,
    # daz_remove_crowd).
    # 284,500 before daz_sit_on (daz-mcp-server-dhu.23).
    # 285,500 before daz_dialog_rules and remember= on daz_respond_to_dialog (dhu.2).
    # 288,500 before cull_offscreen / cull_margin on the three render tools (dhu.16).
    # 289,500 before drape_dforce on daz_sit_on (dhu.31).
    "expert": 290_000,
}


@pytest.mark.parametrize("profile, budget", sorted(BUDGETS.items()))
def test_profile_stays_within_its_context_budget(profile, budget):
    total = sum(profile_budget.measure(profile).values())
    assert total <= budget, (
        f"{profile} tool list is {total:,} chars, ~{total // 4:,} tokens "
        f"(budget {budget:,} chars, ~{budget // 4:,} tokens). Trim descriptions "
        "(move examples to guides/tool_examples.md) or raise the budget deliberately."
    )


def test_no_single_tool_dominates_the_expert_list():
    sizes = profile_budget.measure("expert")
    too_big = {name: size for name, size in sizes.items() if size > 6_000}
    assert not too_big
