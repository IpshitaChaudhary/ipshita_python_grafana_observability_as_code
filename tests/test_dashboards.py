import json
import tomllib
from pathlib import Path

import pytest

from grafana_as_code.dashboards import DASHBOARDS, build, slo_expressions

ROOT = Path(__file__).resolve().parent.parent
CFG = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("key", DASHBOARDS)
def test_panels_have_unique_ids_and_valid_grid(key):
    d = build(CFG, key)
    ids = [p["id"] for p in d["panels"]]
    assert len(ids) == len(set(ids))
    for p in d["panels"]:
        g = p["gridPos"]
        assert g["x"] >= 0 and g["w"] > 0 and g["x"] + g["w"] <= 24, p["title"]


@pytest.mark.parametrize("key", DASHBOARDS)
def test_targets_have_unique_refids(key):
    for p in build(CFG, key)["panels"]:
        refs = [t["refId"] for t in p.get("targets", [])]
        assert len(refs) == len(set(refs)), p["title"]


def test_slo_math_refers_to_defined_refs():
    d = build(CFG, "slo")
    for p in d["panels"]:
        for t in p.get("targets", []):
            if t.get("type") == "math":
                refs = {x["refId"] for x in p["targets"]}
                assert {"RA", "RB"} <= refs


def test_slo_math_matches_hand_calculation():
    ex = slo_expressions(99.9)
    req, err = 1_000_000, 500  # 0.05% errors: half of the 0.1% budget
    env = {"RA": req, "RB": err}
    assert eval(ex["availability"].replace("$", ""), {}, env) == pytest.approx(99.95)
    assert eval(ex["budget_left"].replace("$", ""), {}, env) == pytest.approx(50.0)
    assert eval(ex["burn_rate"].replace("$", ""), {}, env) == pytest.approx(0.5)


def test_committed_dashboards_are_up_to_date():
    for key in DASHBOARDS:
        d = build(CFG, key)
        on_disk = json.loads((ROOT / "dashboards" / f"{d['uid']}.json").read_text(encoding="utf-8"))
        assert on_disk == d, f"run: python -m grafana_as_code.build config.example.toml dashboards ({key})"


def test_example_config_contains_no_real_account_ids():
    text = (ROOT / "config.example.toml").read_text(encoding="utf-8")
    assert "example" in text and not any(c.isdigit() and len(w) == 12 for w in text.split() for c in w[:1])
