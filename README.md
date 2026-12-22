# ipshita_python_grafana_observability_as_code

Generate Grafana dashboards from a ~15-line TOML file instead of building them by hand. Dashboards are plain Python, so they are reviewed in pull requests, tested in CI, and rebuilt identically for any account.

## What you get

| Dashboard | What it answers |
|---|---|
| **Reliability (SLO)** | Is availability above target? How much error budget is left? How fast is it burning (1 h and 6 h)? p50/p95/p99 latency against a target |
| **Load balancer traffic** | Requests, 4xx/5xx, p95 latency, active connections |
| **ECS saturation** | CPU % and memory % per service |
| **SQS queues** | Messages in each dead-letter queue (red at 1), backlog, age of the oldest message, and sent vs received per queue, so a retry storm (received far above sent) is visible at a glance |
| **Cache** | ElastiCache / Valkey / Redis per node: memory used (orange at 70%, red at 80%), engine CPU, connections, evictions and hit rate |
| **Cost** | Estimated charges this month against a budget you set (orange at 80%, red at 100%), what was added per day, and the same per service, so a cost spike shows up the day it starts. Uses the AWS billing metric: us-east-1 only, billing alerts must be on |

All panels read CloudWatch only: no agents to install. The SLO numbers use Grafana server-side expressions, so the maths is visible in each panel.

The error-budget maths (target 99.9% -> 0.1% of requests may fail):

```
availability = 100 * (1 - errors / requests)
budget left  = 100 * (1 - errors / (requests * 0.001))
burn rate    = (errors / requests) / 0.001      # 1x = exactly on target
```

## Use it

```bash
cp config.example.toml config.toml      # put your load balancer / cluster / service names here
python -m grafana_as_code.build config.toml dashboards
```

Copy `dashboards/*.json` to Grafana's dashboards folder and use `provisioning/*.yaml` so they load on start (the CloudWatch data source uses the instance or task role, no keys). Python 3.11+ and no runtime dependencies.

## Develop

```bash
pip install -r requirements-dev.txt
ruff check . && pytest -q
```

Tests check unique panel ids, valid layout, expression references, the SLO maths against a hand calculation, and that the committed `dashboards/` match the generator output. These dashboards are display only and define no alerts.
