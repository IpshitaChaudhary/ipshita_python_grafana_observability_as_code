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


def _titles(d):
    return [p["title"] for p in d["panels"]]


def test_sqs_dashboard_has_a_stat_per_dead_letter_queue_that_turns_red_at_one():
    d = build(CFG, "sqs")
    dlq_panels = [p for p in d["panels"] if p["type"] == "stat"]
    assert [p["title"] for p in dlq_panels] == [f"{q}: messages waiting" for q in CFG["sqs"]["dead_letter_queues"]]
    steps = dlq_panels[0]["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert steps == [{"color": "green", "value": None}, {"color": "red", "value": 1}]
    assert dlq_panels[0]["targets"][0]["metricName"] == "ApproximateNumberOfMessagesVisible"


def test_sqs_dashboard_has_four_panels_per_queue_and_compares_sent_with_received():
    d = build(CFG, "sqs")
    queue = CFG["sqs"]["queues"][0]
    mine = [p for p in d["panels"] if p["title"].startswith(queue)]
    assert len(mine) == 4
    both = next(p for p in mine if p["title"].endswith("sent vs received"))
    assert {t["metricName"] for t in both["targets"]} == {"NumberOfMessagesSent", "NumberOfMessagesReceived"}
    for p in mine:
        assert all(t["dimensions"] == {"QueueName": [queue]} for t in p["targets"])


def test_sqs_panels_do_not_overlap():
    d = build(CFG, "sqs")
    cells = set()
    for p in d["panels"]:
        g = p["gridPos"]
        mine = {(x, y) for x in range(g["x"], g["x"] + g["w"]) for y in range(g["y"], g["y"] + g["h"])}
        assert not cells & mine, p["title"]
        cells |= mine


def test_sqs_dashboard_scales_with_the_config():
    cfg = {**CFG, "sqs": {"queues": ["a", "b"], "dead_letter_queues": ["a-dlq", "b-dlq", "c-dlq", "d-dlq", "e-dlq"]}}
    d = build(cfg, "sqs")
    assert len([p for p in d["panels"] if p["type"] == "stat"]) == 5
    assert len([p for p in d["panels"] if p["type"] == "timeseries"]) == 8


@pytest.mark.parametrize("key", DASHBOARDS)
def test_no_two_panels_overlap_on_any_dashboard(key):
    cells = set()
    for p in build(CFG, key)["panels"]:
        g = p["gridPos"]
        mine = {(x, y) for x in range(g["x"], g["x"] + g["w"]) for y in range(g["y"], g["y"] + g["h"])}
        assert not cells & mine, p["title"]
        cells |= mine


def test_cache_memory_goes_orange_at_70_and_red_at_80_and_the_chart_marks_80():
    d = build(CFG, "cache")
    stat = next(p for p in d["panels"] if p["title"].endswith("memory used") and p["type"] == "stat")
    steps = stat["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert [(s["color"], s["value"]) for s in steps] == [("green", None), ("orange", 70), ("red", 80)]
    chart = next(p for p in d["panels"] if p["title"].endswith("memory used (%)"))
    assert chart["fieldConfig"]["defaults"]["thresholds"]["steps"][-1]["value"] == 80


def test_cache_hit_rate_expression_matches_hand_calculation_and_refers_to_defined_ids():
    d = build(CFG, "cache")
    panel = next(p for p in d["panels"] if p["title"].endswith("hit rate (%)"))
    expr = next(t for t in panel["targets"] if t.get("expression"))["expression"]
    ids = {t["id"] for t in panel["targets"]}
    assert {"m1", "m2"} <= ids
    assert eval(expr, {}, {"m1": 900, "m2": 100}) == pytest.approx(90.0)  # 900 hits, 100 misses


def test_cache_dashboard_queries_each_node_by_cache_cluster_id():
    d = build({**CFG, "cache": {"cluster_ids": ["a-001", "a-002"]}}, "cache")
    nodes = {p["title"].split(":")[0] for p in d["panels"] if ":" in p["title"]}
    assert nodes == {"a-001", "a-002"}
    for p in d["panels"]:
        for t in p.get("targets", []):
            if t.get("namespace"):
                assert t["namespace"] == "AWS/ElastiCache"
                assert list(t["dimensions"]) == ["CacheClusterId"]


def test_cost_dashboard_always_reads_the_billing_region_and_namespace():
    d = build({**CFG, "aws": {"region": "ap-south-1"}}, "cost")
    queried = [t for p in d["panels"] for t in p.get("targets", []) if t.get("namespace")]
    assert queried and {t["namespace"] for t in queried} == {"AWS/Billing"}
    assert {t["region"] for t in queried} == {"us-east-1"}
    assert all(t["dimensions"]["Currency"] == ["USD"] for t in queried)


def test_cost_budget_colours_the_month_to_date_stat():
    d = build({**CFG, "cost": {"monthly_budget_usd": 500, "services": ["AmazonEC2"]}}, "cost")
    stat = next(p for p in d["panels"] if p["type"] == "stat")
    steps = stat["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert [(s["color"], s["value"]) for s in steps] == [("green", None), ("orange", 400), ("red", 500)]


def test_cost_per_service_lines_follow_the_config_and_daily_math_refers_to_defined_ids():
    cfg = {**CFG, "cost": {"monthly_budget_usd": 100, "services": ["AmazonEC2", "AWSLambda", "AmazonS3"]}}
    d = build(cfg, "cost")
    by_service = next(p for p in d["panels"] if p["title"] == "Month to date by service (USD)")
    assert [t["dimensions"]["ServiceName"] for t in by_service["targets"]] == [["AmazonEC2"], ["AWSLambda"], ["AmazonS3"]]
    daily = next(p for p in d["panels"] if p["title"] == "Added per day by service (USD)")
    ids = {t["id"] for t in daily["targets"]}
    for t in daily["targets"]:
        if t.get("expression"):
            assert t["expression"].removeprefix("DIFF(").removesuffix(")") in ids
    assert len(daily["targets"]) == 6  # a hidden total and a DIFF per service
