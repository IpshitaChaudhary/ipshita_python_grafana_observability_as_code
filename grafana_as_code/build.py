"""python -m grafana_as_code.build [config.toml] [out_dir]  -> writes one JSON file per dashboard."""
import json
import sys
import tomllib
from pathlib import Path

from .dashboards import DASHBOARDS, build


def main(config="config.example.toml", out="dashboards"):
    cfg = tomllib.loads(Path(config).read_text(encoding="utf-8"))
    Path(out).mkdir(exist_ok=True)
    for key in DASHBOARDS:
        d = build(cfg, key)
        Path(out, f"{d['uid']}.json").write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
        print("wrote", d["uid"], len(d["panels"]), "panels")


if __name__ == "__main__":
    main(*sys.argv[1:3])
