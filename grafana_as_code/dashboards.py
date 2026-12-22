"""The dashboards: SLO / error budget, load balancer traffic, ECS saturation, SQS queues, cache, cost."""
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


def sqs(cfg):
    """Queue health. Dead-letter queues first: anything in one is work that failed for good."""
    region, queues, dlqs = cfg["aws"]["region"], cfg["sqs"]["queues"], cfg["sqs"]["dead_letter_queues"]
    q = lambda r, name, metric, stat, label="", period="300": p.cw(
        r, "AWS/SQS", metric, {"QueueName": [name]}, stat, region, period, label=label or metric)
    out = [p.text("# Queues\nDead-letter queues should stay at **0**. For each queue, *received* far above *sent* "
                  "means messages are being retried: a retry storm.", 0, 0)]
    stuck = p.thresholds(("green", None), ("red", 1))
    for i, name in enumerate(dlqs):
        out.append(p.stat(f"{name}: messages waiting", [q("A", name, "ApproximateNumberOfMessagesVisible", "Maximum", name)],
                          (i % 4) * 6, 3 + (i // 4) * 4, h=4, steps=stuck, decimals=0,
                          desc="Messages that failed too often and were moved aside. Look at one, fix the cause, redrive."))
    top = 3 + ((len(dlqs) + 3) // 4) * 4
    for i, name in enumerate(queues):
        y = top + i * 16
        out.append(p.timeseries(f"{name} backlog", [q("A", name, "ApproximateNumberOfMessagesVisible", "Maximum", "waiting")],
                                0, y, desc="Messages waiting to be picked up. A line that only climbs means consumers are behind."))
        out.append(p.timeseries(f"{name} age of oldest message", [q("A", name, "ApproximateAgeOfOldestMessage", "Maximum", "oldest")],
                                12, y, unit="s", desc="How long the oldest message has waited. This is the delay users feel."))
        out.append(p.timeseries(f"{name} sent vs received", [q("A", name, "NumberOfMessagesSent", "Sum", "sent"),
                                                              q("B", name, "NumberOfMessagesReceived", "Sum", "received")],
                                0, y + 8, desc="Received well above sent = the same messages come back again and again."))
        out.append(p.timeseries(f"{name} deleted (finished)", [q("A", name, "NumberOfMessagesDeleted", "Sum", "deleted")],
                                12, y + 8, desc="Messages processed successfully. Compare with sent."))
    return out


def cache(cfg):
    """Cache health per node. Memory goes first: past ~80% keys are evicted or writes refused."""
    region = cfg["aws"]["region"]
    out = [p.text("# Cache (ElastiCache / Valkey / Redis)\nMemory past **80%** means keys are evicted or writes refused, "
                  "depending on the eviction policy. A falling hit rate sends more traffic to the database.", 0, 0)]
    memory = p.thresholds(("green", None), ("orange", 70), ("red", 80))
    cpu = p.thresholds(("green", None), ("orange", 60), ("red", 80))
    for i, node in enumerate(cfg["cache"]["cluster_ids"]):
        y = 3 + i * 21
        dims = {"CacheClusterId": [node]}
        q = lambda r, metric, stat, label="", ident="", dims=dims: p.cw(
            r, "AWS/ElastiCache", metric, dims, stat, region, label=label or metric, ident=ident)
        hits = [p.hidden(q("A", "CacheHits", "Sum", ident="m1")), p.hidden(q("B", "CacheMisses", "Sum", ident="m2")),
                p.metric_math("C", "100*m1/(m1+m2)", "hit rate", region)]
        out += [
            p.stat(f"{node}: memory used", [q("A", "DatabaseMemoryUsagePercentage", "Maximum", "memory")], 0, y,
                   h=5, unit="percent", decimals=0, steps=memory, desc="Share of the memory limit holding data."),
            p.stat(f"{node}: engine CPU", [q("A", "EngineCPUUtilization", "Maximum", "cpu")], 6, y,
                   h=5, unit="percent", decimals=0, steps=cpu,
                   desc="Load on the single thread that runs commands, not on the whole host."),
            p.stat(f"{node}: connections", [q("A", "CurrConnections", "Maximum", "connections")], 12, y,
                   h=5, decimals=0, desc="Clients connected now. A step up after a deploy can mean connections leak."),
            p.stat(f"{node}: evictions (1 hour)", [q("A", "Evictions", "Sum", "evictions")], 18, y,
                   h=5, decimals=0, steps=p.thresholds(("green", None), ("orange", 1)), time_from="1h",
                   desc="Keys removed to make room. Anything above 0 means the cache is too small for its data."),
            p.timeseries(f"{node}: memory used (%)", [q("A", "DatabaseMemoryUsagePercentage", "Maximum", "memory")],
                         0, y + 5, unit="percent", line_at=80),
            p.timeseries(f"{node}: hit rate (%)", hits, 12, y + 5, unit="percent",
                         desc="Hits as a share of all lookups. Misses go to the database."),
            p.timeseries(f"{node}: engine CPU (%)", [q("A", "EngineCPUUtilization", "Maximum", "cpu")],
                         0, y + 13, unit="percent"),
            p.timeseries(f"{node}: evictions and connections",
                         [q("A", "Evictions", "Sum", "evictions"), q("B", "CurrConnections", "Maximum", "connections")],
                         12, y + 13),
        ]
    return out


BILLING_REGION = "us-east-1"  # AWS publishes the billing metric here and nowhere else
BILLING_PERIOD = "21600"  # one data point every 6 hours


def cost(cfg):
    """Estimated charges this month, per day and per service. Needs billing alerts turned on in the account."""
    budget = cfg["cost"]["monthly_budget_usd"]
    services = cfg["cost"]["services"]
    total = {"Currency": ["USD"]}
    month = lambda r, dims, ident="", label="": p.cw(
        r, "AWS/Billing", "EstimatedCharges", dims, "Maximum", BILLING_REGION, BILLING_PERIOD, label=label, ident=ident)
    daily = lambda r, dims, ident, label: [
        p.hidden(p.cw(r, "AWS/Billing", "EstimatedCharges", dims, "Maximum", BILLING_REGION, "86400", ident=ident)),
        p.metric_math(chr(ord(r) + 1), f"DIFF({ident})", label, BILLING_REGION, "86400")]
    near = p.thresholds(("green", None), ("orange", round(budget * 0.8)), ("red", budget))
    out = [
        p.text("# Cost\nEstimated charges so far this month, from the AWS billing metric (updated every ~6 hours; "
               "published in us-east-1 only, once billing alerts are on). The per-day lines are the change between "
               "days: a spike here is a bill surprise. The first day of a month shows a dip because the total resets.",
               0, 0),
        p.stat("Month to date (USD)", [month("A", total, label="month to date")], 0, 3, w=8, h=5,
               unit="currencyUSD", decimals=0, steps=near, time_from="2d",
               desc=f"Orange at 80% and red at {budget} USD, the monthly budget in the config."),
        p.timeseries("Month to date (USD)", [month("A", total, label="month to date")], 8, 3, w=16, h=8,
                     unit="currencyUSD", line_at=budget),
        p.timeseries("Added per day (USD)", daily("A", total, "m1", "added per day"), 0, 11, unit="currencyUSD",
                     desc="Day-over-day change of the month-to-date total."),
    ]
    targets = []
    for i, name in enumerate(services):
        targets += daily(chr(ord("A") + 2 * i), {"Currency": ["USD"], "ServiceName": [name]}, f"s{i}", name)
    out.append(p.timeseries("Added per day by service (USD)", targets, 12, 11, unit="currencyUSD",
                            desc="One line per service in the config. A new line that appears is a new cost."))
    out.append(p.timeseries("Month to date by service (USD)",
                            [month(chr(ord("A") + i), {"Currency": ["USD"], "ServiceName": [name]}, label=name)
                             for i, name in enumerate(services)], 0, 19, w=24, unit="currencyUSD"))
    return out


DASHBOARDS = {"slo": ("Reliability (SLO)", slo, "now-30d"), "alb": ("Load balancer traffic", alb, "now-6h"),
              "ecs": ("ECS saturation", ecs, "now-6h"),
              "sqs": ("SQS queues", sqs, "now-6h"),
              "cache": ("Cache", cache, "now-6h"),
              "cost": ("Cost", cost, "now-30d")}


def build(cfg, key):
    title, fn, start = DASHBOARDS[key]
    panels = fn(cfg)
    for n, panel in enumerate(panels, 1):
        panel["id"] = n
    return {"uid": f"obs-{key}", "title": f"Observability - {title}", "tags": ["observability-as-code"],
            "schemaVersion": 39, "version": 1, "editable": False, "refresh": "5m", "timezone": "",
            "time": {"from": start, "to": "now"}, "panels": panels,
            "links": [{"title": d[0], "type": "link", "url": f"/d/obs-{k}"} for k, d in DASHBOARDS.items()]}
