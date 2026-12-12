"""The three dashboards: SLO / error budget, load balancer traffic, ECS saturation."""
from . import panels as p


def slo_expressions(target_pct):
    """Server-side math used by the SLO stats. Inputs RA (requests) and RB (5xx errors) are summed series."""
    budget = round((100 - target_pct) / 100, 6)  # 0.001, no float noise
    return {"availability": "100*(1-$RB/$RA)",
            "budget_left": f"100*(1-$RB/($RA*{budget}))",
            "burn_rate": f"($RB/$RA)/{budget}"}


def _slo_inputs(lb, region, period):
    req = p.cw("A", "AWS/ApplicationELB", "RequestCount", {"LoadBalancer": [lb]}, "Sum", region, period)
    err = p.cw("B", "AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", {"LoadBalancer": [lb]}, "Sum", region, period)
    return [p.hidden(req), p.hidden(err), p.hidden(p.reduce_sum("RA", "A")), p.hidden(p.reduce_sum("RB", "B"))]


def slo(cfg):
    lb, region = cfg["alb"]["load_balancer"], cfg["aws"]["region"]
    target = cfg["slo"]["availability_target"]
    ex = slo_expressions(target)
    good = p.thresholds(("red", None), ("orange", 99.5), ("green", target))
    left = p.thresholds(("red", None), ("orange", 20), ("green", 50))
    burn = p.thresholds(("green", None), ("orange", 2), ("red", 6))
    daily = [p.hidden(p.cw("A", "AWS/ApplicationELB", "RequestCount", {"LoadBalancer": [lb]}, "Sum", region, "86400", ident="m1")),
             p.hidden(p.cw("B", "AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", {"LoadBalancer": [lb]}, "Sum", region, "86400", ident="m2")),
             p.metric_math("C", "100*(1-m2/m1)", "availability", region, "86400")]
    lat = [p.cw(r, "AWS/ApplicationELB", "TargetResponseTime", {"LoadBalancer": [lb]}, s, region, "3600", label=s)
           for r, s in (("A", "p50"), ("B", "p95"), ("C", "p99"))]
    return [
        p.text(f"# Reliability (SLO)\nTarget: **{target}%** of requests succeed (no 5xx). "
               "Error budget = the share allowed to fail.", 0, 0),
        p.stat("Availability (30 days)", _slo_inputs(lb, region, "86400") + [p.math("D", ex["availability"])], 0, 3,
               unit="percent", decimals=3, steps=good, time_from="30d"),
        p.stat("Error budget left (30 days)", _slo_inputs(lb, region, "86400") + [p.math("D", ex["budget_left"])], 6, 3,
               unit="percent", decimals=0, steps=left, time_from="30d",
               desc="100% = no failures, 0% = budget spent, negative = target missed."),
        p.stat("Burn rate (1 hour)", _slo_inputs(lb, region, "300") + [p.math("D", ex["burn_rate"])], 12, 3,
               decimals=1, steps=burn, time_from="1h", desc="1x = exactly on target; 6x drains a 30-day budget in 5 days."),
        p.stat("Burn rate (6 hours)", _slo_inputs(lb, region, "300") + [p.math("D", ex["burn_rate"])], 18, 3,
               decimals=1, steps=burn, time_from="6h"),
        p.timeseries("Daily availability (%)", daily, 0, 8, 12, 8, "percent", line_at=target),
        p.timeseries(f"Latency p50 / p95 / p99 (target p95 < {cfg['slo']['latency_p95_seconds']} s)", lat, 12, 8, 12, 8,
                     "s", line_at=cfg["slo"]["latency_p95_seconds"]),
    ]


def alb(cfg):
    lb, region = cfg["alb"]["load_balancer"], cfg["aws"]["region"]
    q = lambda r, m, s, l: p.cw(r, "AWS/ApplicationELB", m, {"LoadBalancer": [lb]}, s, region, label=l)
    return [
        p.timeseries("Requests", [q("A", "RequestCount", "Sum", "requests")], 0, 0),
        p.timeseries("Errors", [q("A", "HTTPCode_Target_4XX_Count", "Sum", "4xx"), q("B", "HTTPCode_Target_5XX_Count", "Sum", "5xx")], 12, 0),
        p.timeseries("Latency", [q("A", "TargetResponseTime", "p95", "p95")], 0, 8, unit="s"),
        p.timeseries("Active connections", [q("A", "ActiveConnectionCount", "Sum", "connections")], 12, 8),
    ]


def ecs(cfg):
    region, cluster = cfg["aws"]["region"], cfg["ecs"]["cluster"]
    out = []
    for i, svc in enumerate(cfg["ecs"]["services"]):
        dims = {"ClusterName": [cluster], "ServiceName": [svc]}
        out.append(p.timeseries(f"{svc} CPU %", [p.cw("A", "AWS/ECS", "CPUUtilization", dims, "Average", region, label="cpu")],
                                0, i * 8, unit="percent"))
        out.append(p.timeseries(f"{svc} memory %", [p.cw("A", "AWS/ECS", "MemoryUtilization", dims, "Average", region, label="memory")],
                                12, i * 8, unit="percent"))
    return out


DASHBOARDS = {"slo": ("Reliability (SLO)", slo, "now-30d"), "alb": ("Load balancer traffic", alb, "now-6h"),
              "ecs": ("ECS saturation", ecs, "now-6h")}


def build(cfg, key):
    title, fn, start = DASHBOARDS[key]
    panels = fn(cfg)
    for n, panel in enumerate(panels, 1):
        panel["id"] = n
    return {"uid": f"obs-{key}", "title": f"Observability - {title}", "tags": ["observability-as-code"],
            "schemaVersion": 39, "version": 1, "editable": False, "refresh": "5m", "timezone": "",
            "time": {"from": start, "to": "now"}, "panels": panels,
            "links": [{"title": d[0], "type": "link", "url": f"/d/obs-{k}"} for k, d in DASHBOARDS.items()]}
