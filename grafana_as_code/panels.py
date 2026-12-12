"""Small helpers that return Grafana panel/target dicts. No Grafana or AWS libraries needed."""

CW = {"type": "cloudwatch", "uid": "cloudwatch"}
EXPR = {"type": "__expr__", "uid": "__expr__"}


def cw(ref, namespace, metric, dims, stat, region, period="300", label="", hide=False, ident=""):
    """One CloudWatch metric query. `dims` maps dimension name -> list of values."""
    return {"refId": ref, "datasource": CW, "queryMode": "Metrics", "region": region, "namespace": namespace,
            "metricName": metric, "dimensions": dims, "statistic": stat, "period": period, "matchExact": True,
            "metricQueryType": 0, "metricEditorMode": 0, "id": ident, "label": label, "hide": hide}


def metric_math(ref, expression, label, region, period="300"):
    """CloudWatch metric-math query that refers to other queries by their `ident`."""
    return {"refId": ref, "datasource": CW, "queryMode": "Metrics", "region": region, "metricQueryType": 0,
            "metricEditorMode": 1, "expression": expression, "id": "x" + ref.lower(), "statistic": "Average",
            "period": period, "label": label}


def reduce_sum(ref, source):
    """Grafana server-side expression: sum a series into one number."""
    return {"refId": ref, "datasource": EXPR, "type": "reduce", "expression": source, "reducer": "sum",
            "settings": {"mode": "dropNN"}}


def math(ref, expression):
    return {"refId": ref, "datasource": EXPR, "type": "math", "expression": expression}


def hidden(target):
    return {**target, "hide": True}


def thresholds(*steps):
    """thresholds(("green", None), ("orange", 99.5)) -> Grafana threshold block."""
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in steps]}


def stat(title, targets, x, y, w=6, h=5, unit=None, desc="", steps=None, decimals=None, time_from=None):
    p = {"type": "stat", "title": title, "description": desc, "datasource": CW, "targets": targets,
         "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "options": {"colorMode": "value", "graphMode": "none", "reduceOptions": {"calcs": ["lastNotNull"]}},
         "fieldConfig": {"defaults": {"unit": unit or "short", "thresholds": steps or thresholds(("green", None)),
                                      "color": {"mode": "thresholds"}}, "overrides": []}}
    if decimals is not None:
        p["fieldConfig"]["defaults"]["decimals"] = decimals
    if time_from:  # per-panel time window, e.g. "30d"
        p.update({"timeFrom": time_from, "hideTimeOverride": True})
    return p


def timeseries(title, targets, x, y, w=12, h=8, unit=None, desc="", line_at=None):
    d = {"unit": unit or "short", "custom": {"lineWidth": 2, "fillOpacity": 15, "spanNulls": True},
         "color": {"mode": "palette-classic"}}
    if line_at is not None:  # a dashed threshold line, e.g. the SLO target
        d["custom"]["thresholdsStyle"] = {"mode": "dashed"}
        d["thresholds"] = thresholds(("transparent", None), ("red", line_at))
    return {"type": "timeseries", "title": title, "description": desc, "datasource": CW, "targets": targets,
            "gridPos": {"x": x, "y": y, "w": w, "h": h}, "options": {"legend": {"displayMode": "list"}},
            "fieldConfig": {"defaults": d, "overrides": []}}


def text(md, x, y, w=24, h=3):
    return {"type": "text", "title": "", "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "options": {"mode": "markdown", "content": md}}
