"""End-to-end pipeline (provided). Each step reads the previous steps' outputs from reports/ and runs/."""
from __future__ import annotations

import json
from pathlib import Path

from benchmarks.tau2_bench_lite import load_tasks
from eval_runner import run as run_eval

from . import audit, failures, manifest, metrics, ofat, preflight
from .common import (BENCH_DIR, CALIBRATION, CONFIG, HARNESS_DIR, OTHER_BUCKET, REPORTS, ROOT, RUNS, SLICES, load_yaml, read_jsonl,
                     write_csv, write_json)

BASELINE_CONFIG = {"harness": "team", "simulator": "ref", "model": "team"}
K = 4
N_TRIALS = 4


def step_preflight() -> dict:
    cfg = load_yaml(CONFIG / "eval_config.yaml")
    out = {"pin": preflight.verify_pin(BENCH_DIR), "harness_pin": preflight.verify_harness_pin(HARNESS_DIR),
           "lockfile": preflight.check_lockfile(ROOT / "requirements.lock"),
           "checksums": preflight.verify_checksums(SLICES / "SHA256SUMS"),
           "guardrail_problems": preflight.validate_guardrails(cfg)}
    if out["guardrail_problems"]:
        raise SystemExit("guardrails invalid — refusing to run anything: " + "; ".join(out["guardrail_problems"]))
    pilot_dir = RUNS / "pilot_3tasks"
    run_eval("tau2-bench-retail", SLICES / "retail_dev_task_ids.json", 1, 2.00, pilot_dir, limit=3)
    out["pilot_problems"] = preflight.verify_pilot(pilot_dir, 3)
    health = read_jsonl(CALIBRATION / "sim_health_log.jsonl")
    decision, reason = preflight.should_fallback(health, spent_usd=0.0, budget_usd=cfg["guardrails"]["max_budget_usd"])
    out["fallback"] = {"use_bfcl_fallback": decision, "reason": reason}
    out["ok"] = (out["pin"]["ok"] and out["harness_pin"]["ok"] and out["lockfile"]["ok"]
                 and all(out["checksums"].values()) and not out["pilot_problems"])
    write_json(REPORTS / "preflight.json", out)
    return out


def step_audit() -> dict:
    return audit.run_block1()


def step_ofat() -> dict:
    return ofat.run_block2()


def step_baseline() -> dict:
    clean = SLICES / "retail_dev_clean_task_ids.json"
    if not clean.exists():
        raise SystemExit("run the audit step first (needs slices/retail_dev_clean_task_ids.json)")
    out_dir = RUNS / "baseline_dev"
    summary = run_eval("tau2-bench-retail", clean, N_TRIALS, 15.0, out_dir, **BASELINE_CONFIG)
    if summary["stopped_early"]:
        raise SystemExit("baseline run hit the budget cap — pass^k would be computed on missing trials")
    recs = read_jsonl(out_dir / "results.jsonl")
    registry, pricing = load_yaml(CONFIG / "models.yaml"), load_yaml(CONFIG / "pricing.yaml")
    rel = metrics.reliability(recs, K)
    econ = metrics.unit_economics(recs, registry, pricing)
    rules = load_yaml(CONFIG / "audit_rules.yaml")
    rows = failures.failure_breakdown(recs, load_tasks(), rules)
    prio = failures.prioritise(rows, load_yaml(CONFIG / "fix_leverage.yaml"))
    write_csv(REPORTS / "failure_breakdown.csv", rows, ["task_id", "trial", "attempt", "status", "bucket", "evidence"])
    write_csv(REPORTS / "failure_priority.csv", prio,
              ["rank", "bucket", "count", "share", "leverage", "priority_score"])
    other_share = next(p["share"] for p in prio if p["bucket"] == OTHER_BUCKET)
    meta = {"domain": "tau2-bench-retail", "benchmark_commit_sha": json.loads((BENCH_DIR / "PIN.json").read_text(encoding="utf-8"))["commit_sha"],
            "N": rel["N_tasks"], "k": K, "n": N_TRIALS, "simulator": load_yaml(CONFIG / "models.yaml")["simulators"][
                BASELINE_CONFIG["simulator"]]["snapshot"], "config": BASELINE_CONFIG, "runner_spent_usd": summary["spent_usd"]}
    result = {"metadata": meta, "reliability": rel, "economics": econ, "other_share": other_share,
              "top2": [p["bucket"] for p in prio[:2]]}
    write_json(REPORTS / "baseline_metrics.json", result)
    return result


def step_manifest(team_name: str) -> dict:
    baseline = json.loads((REPORTS / "baseline_metrics.json").read_text(encoding="utf-8"))
    excl = json.loads((REPORTS / "audit_exclusions.json").read_text(encoding="utf-8"))["exclusions"]
    m = manifest.build_manifest(team_name, baseline, excl, K, N_TRIALS, **BASELINE_CONFIG)
    manifest.write_manifest(m, ROOT / "baseline_manifest.yaml")
    return m


def _team_note_text(md: str) -> list[str]:
    """Non-blank lines written under a '> TEAM NOTE' prompt, up to the next '#' heading."""
    out, inside = [], False
    for ln in md.splitlines():
        if ln.lstrip().startswith("> TEAM NOTE"):
            inside = True
        elif ln.startswith("#"):
            inside = False
        elif inside and ln.strip():
            out.append(ln.strip())
    return out


def _has_own_edits(old: str, new: str) -> bool:
    """True when the existing report holds TEAM NOTE text the fresh render does not (i.e. the student wrote it).
    Regenerated numbers, timestamps or SHAs elsewhere in the report do not count."""
    return bool(set(_team_note_text(old)) - set(_team_note_text(new)))


def check_integrity() -> list[str]:
    """Re-verify, at report time, the inputs the numbers depend on: the benchmark tree against PIN.json and the
    slice files against SHA256SUMS, plus the preflight verdict on disk. Returns the problems (empty = clean)."""
    problems = []
    if not preflight.verify_pin(BENCH_DIR)["ok"]:
        problems.append("benchmark tree does not match benchmarks/tau2_bench_lite/PIN.json")
    bad = [k for k, ok in preflight.verify_checksums(SLICES / "SHA256SUMS").items() if not ok]
    if bad:
        problems.append("slice checksum mismatch: " + ", ".join(sorted(bad)))
    pre = REPORTS / "preflight.json"
    if not pre.exists():
        problems.append("reports/preflight.json missing (run `python -m lab20 preflight` first)")
    elif not json.loads(pre.read_text(encoding="utf-8")).get("ok"):
        problems.append("reports/preflight.json records a failed preflight")
    return problems


def step_report(force: bool = False) -> Path:
    """Write report_individual.md. Refuses (SystemExit) when check_integrity() finds the benchmark or slices
    modified, so a report can never be produced from tampered inputs. If report_individual.md already holds the
    student's own edits, never overwrite it: write report_individual.generated.md instead (use force=True /
    --force to overwrite on purpose)."""
    problems = check_integrity()
    if problems:
        raise SystemExit("integrity check failed - refusing to write the report:\n  - " + "\n  - ".join(problems))
    from .report import render_report
    text, out = render_report(), ROOT / "report_individual.md"
    if out.exists() and not force and _has_own_edits(out.read_text(encoding="utf-8"), text):
        out = ROOT / "report_individual.generated.md"
    out.write_text(text, encoding="utf-8")
    return out
