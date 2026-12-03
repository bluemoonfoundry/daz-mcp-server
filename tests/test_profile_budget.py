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
    "expert": 277_000,
}


@pytest.mark.parametrize("profile, budget", sorted(BUDGETS.items()))
def test_profile_stays_within_its_context_budget(profile, budget):
    total = sum(profile_budget.measure(profile).values())
    assert total <= budget, (
        f"{profile} tool list is {total:,} chars (budget {budget:,}). Trim descriptions "
        "(move examples to guides/tool_examples.md) or raise the budget deliberately."
    )


def test_no_single_tool_dominates_the_expert_list():
    sizes = profile_budget.measure("expert")
    too_big = {name: size for name, size in sizes.items() if size > 6_000}
    assert not too_big
