"""Reporters: report.json (everything), report.md (for humans and PR comments), junit.xml (for CI dashboards)."""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from .invariants import Result, RunData


def neuron_rows(run: RunData) -> list[dict[str, Any]]:
    rows = []
    for s in run.specs:
        uid = run.uids.get(s.name)
        n = run.final.neurons.get(uid, {}) if uid is not None else {}
        p = run.procs.get(s.name)
        if p is None or not p.started:
            status = "offline (by design)"
        elif p.exit_code is not None:
            status = f"exited {p.exit_code}"
        else:
            status = "running"
        rows.append({
            "name": s.name, "role": s.role, "uid": uid, "expect": s.expect, "status": status,
            "incentive": n.get("incentive", 0.0), "dividends": n.get("dividends", 0.0),
            "emission": n.get("emission", 0.0), "stake": n.get("total_stake", 0.0),
            "validator_permit": n.get("validator_permit", False), "last_update": n.get("last_update"),
            "axon": n.get("axon"),
        })
    return rows


def build(run: RunData, results: list[Result], meta: dict[str, Any]) -> dict[str, Any]:
    passed = all(r.ok for r in results)
    return {
        "subnetci": meta.get("version"),
        "passed": passed,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "meta": meta,
        "neurons": neuron_rows(run),
        "invariants": [asdict(r) for r in results],
        "blocks": {"observe_from": run.observe_from_block, "end": run.end_block, "tempo": run.tempo,
                   "snapshots": len(run.snapshots), "epochs_observed": run.epochs_observed,
                   "weight_snapshots": len(run.weights)},
        "final_weights": run.weights[-1].rows if run.weights else {},
    }


def markdown(report: dict[str, Any]) -> str:
    m = report["meta"]
    ok = report["passed"]
    out = [f"## SubnetCI: {'PASSED' if ok else 'FAILED'}", ""]
    b = report["blocks"]
    out.append(f"netuid {m.get('netuid')} on `{m.get('image', m.get('endpoint'))}` · tempo {b['tempo']} · observed "
               f"blocks {b['observe_from']}–{b['end']} ({b['epochs_observed']} epochs after warm-up) · "
               f"{m.get('duration_s', 0):.0f}s")
    out += ["", "| invariant | result | summary |", "| --- | --- | --- |"]
    for r in report["invariants"]:
        mark = "skip" if r.get("skipped") else ("pass" if r["ok"] else "**FAIL**")
        out.append(f"| `{r['name']}` | {mark} | {r['summary']} |")
    out += ["", "| neuron | role | uid | status | expect | incentive | dividends | permit |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for n in report["neurons"]:
        out.append(f"| {n['name']} | {n['role']} | {n['uid']} | {n['status']} | {n['expect']} | "
                   f"{n['incentive']:.4f} | {n['dividends']:.4f} | {'yes' if n['validator_permit'] else 'no'} |")
    failing = [r for r in report["invariants"] if not r["ok"]]
    if failing:
        out += ["", "### Failures"]
        for r in failing:
            out.append(f"- **{r['name']}**: {r['summary']}")
            for d in r.get("details", []):
                out.append("  " + d.replace("\n", "\n  "))
    out.append("")
    return "\n".join(out)


def junit(report: dict[str, Any]) -> str:
    cases = []
    for r in report["invariants"]:
        body = ""
        if r.get("skipped"):
            body = "<skipped/>"
        elif not r["ok"]:
            body = f"<failure message={quoteattr(r['summary'])}>{escape(chr(10).join(r.get('details', [])))}</failure>"
        cases.append(f'  <testcase classname="subnetci" name={quoteattr(r["name"])}>{body}</testcase>')
    fails = sum(1 for r in report["invariants"] if not r["ok"])
    skips = sum(1 for r in report["invariants"] if r.get("skipped"))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<testsuite name="subnetci" tests="{len(cases)}" failures="{fails}" skipped="{skips}">\n'
            + "\n".join(cases) + "\n</testsuite>\n")


def write(report: dict[str, Any], out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {"json": out_dir / "report.json", "md": out_dir / "report.md", "junit": out_dir / "junit.xml"}
    paths["json"].write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    paths["md"].write_text(markdown(report), encoding="utf-8")
    paths["junit"].write_text(junit(report), encoding="utf-8")
    return paths
