"""Block 3.4 — build, validate and freeze baseline_manifest.yaml (Gate 4)."""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .common import BENCH_DIR, CONFIG, HARNESS_DIR, ROOT, SLICES, load_yaml
from .preflight import (check_lockfile, sha256_file, tree_sha256, verify_checksums, verify_harness_pin, verify_pin)

SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ICT = timezone(timedelta(hours=7))


def harness_commit_sha(path: Path = HARNESS_DIR) -> dict:
    """Commit SHA of the team harness.
    * inside a git work tree whose top level is this lab folder: ``git rev-parse HEAD`` + ``dirty`` =
      (``git status --porcelain -- <path>`` non-empty), source "git";
    * otherwise (e.g. a zip hand-out, or the lab unpacked inside some unrelated outer repository whose HEAD says
      nothing about this harness): sha1 of the tree_sha256 string of the harness folder, source "content-sha1",
      dirty False.
    Return {"sha": 40-hex, "source": ..., "dirty": bool}."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path, capture_output=True, text=True,
                             check=True).stdout.strip()
        if Path(top).resolve() != ROOT.resolve():
            raise subprocess.CalledProcessError(1, "git")
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=path, capture_output=True,
                               text=True, check=True).stdout.strip() != ""
        if SHA1_RE.match(sha):
            return {"sha": sha, "source": "git", "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        pass
    return {"sha": hashlib.sha1(tree_sha256(path).encode()).hexdigest(), "source": "content-sha1", "dirty": False}


def compute_budget_cap(full_run_cost_usd: float, sprint_plan: dict) -> float:
    """Hard budget cap for N21-N23 = full_run_cost x (sum of sprint full_runs + regression_runs) x (1 + safety_margin),
    rounded UP to the next cent (beware float noise: round to 6 decimals before the ceiling)."""
    total_runs = (
        sum(s["full_runs"] for s in sprint_plan["sprints"].values())
        + sprint_plan["regression_runs"]
    )
    raw = full_run_cost_usd * total_runs * (1.0 + sprint_plan["safety_margin"])
    cents = math.ceil(round(round(raw, 6) * 100, 6))
    return cents / 100.0


def build_manifest(team_name: str, baseline: dict, exclusions: list[dict], k: int, n_trials: int,
                   harness: str = "team", simulator: str = "ref", model: str = "team",
                   frozen_at: str | None = None) -> dict:
    """Assemble the manifest following the template in the lab guide (same keys, same order).

    * benchmark.repo_commit_sha  <- PIN.json commit_sha (only if the tree hash still matches PIN.json, else raise)
    * benchmark.task_ids_sha256  <- sha256 of the ORIGINAL slices/retail_dev_task_ids.json (must match SHA256SUMS)
    * benchmark.total_tasks      <- number of ids in that file; also add evaluated_tasks (after exclusions)
    * harness.git_commit_sha     <- harness_commit_sha() (the team's own commit) + sha_source + dirty
    * harness.release_sha / release_tree_match <- agent_harness/PIN.json and verify_harness_pin(HARNESS_DIR)
    * harness.system_prompt_sha256 <- sha256 of the prompt file of the harness used for the baseline
    * models.*                   <- SNAPSHOT ids (never aliases) + params from config/models.yaml
    * protocol.hard_budget_cap_usd_n21_n23 <- compute_budget_cap(baseline full_run_cost_usd, sprint_plan)
    * baseline_metrics           <- rounded: rates 4 d.p., USD 4 d.p., seconds 2 d.p.
    * environment                <- python version, requirements.lock sha256 and the INSTALLED versions
                                    (check_lockfile); refuse to build if the lockfile check fails
    """
    registry = load_yaml(CONFIG / "models.yaml")
    guard = load_yaml(CONFIG / "eval_config.yaml")["guardrails"]
    pin = json.loads((BENCH_DIR / "PIN.json").read_text(encoding="utf-8"))
    rel = baseline["reliability"]
    econ = baseline["economics"]

    bench_pin = verify_pin(BENCH_DIR)
    if not bench_pin["ok"]:
        raise ValueError("refusing to build manifest: benchmark tree does not match PIN.json")

    sums = verify_checksums(SLICES / "SHA256SUMS")
    if not sums.get("retail_dev_task_ids.json"):
        raise ValueError("refusing to build manifest: slices/retail_dev_task_ids.json failed SHA256SUMS check")

    lock_path = ROOT / "requirements.lock"
    lock = check_lockfile(lock_path)
    if not lock["ok"]:
        raise ValueError("refusing to build manifest: lockfile mismatches: " + "; ".join(lock["mismatches"]))

    task_ids_path = SLICES / "retail_dev_task_ids.json"
    orig_tasks = json.loads(task_ids_path.read_text(encoding="utf-8"))["task_ids"]

    hc = harness_commit_sha(HARNESS_DIR)
    hpin = verify_harness_pin(HARNESS_DIR)
    prompt_rel = registry["harnesses"][harness]["system_prompt"]
    prompt_sha = sha256_file(ROOT / prompt_rel)

    target_entry = registry["targets"][model]
    sim_entry = registry["simulators"][simulator]
    sprint_plan = load_yaml(CONFIG / "sprint_plan.yaml")
    budget_cap = compute_budget_cap(float(econ["full_run_cost_usd"]), sprint_plan)

    ts = frozen_at or datetime.now(ICT).isoformat(timespec="seconds")
    excl_entries = [
        {"id": e["id"], "reason": e["reason"], "trajectories": list(e.get("trajectories", []))}
        for e in exclusions
    ]

    return {
        "team_name": team_name,
        "frozen_at": ts,
        "benchmark": {
            "name": "tau2-bench-retail",
            "version": pin["version"],
            "repo_commit_sha": pin["commit_sha"],
            "tree_sha256": pin["tree_sha256"],
            "task_ids_file": "slices/retail_dev_task_ids.json",
            "task_ids_sha256": sha256_file(task_ids_path),
            "total_tasks": len(orig_tasks),
            "evaluated_tasks": int(rel["N_tasks"]),
            "audit_exclusions": excl_entries,
        },
        "harness": {
            "name": harness,
            "git_commit_sha": hc["sha"],
            "sha_source": hc["source"],
            "dirty": hc["dirty"],
            "release_sha": hpin["release_sha"],
            "release_tree_match": hpin["ok"],
            "system_prompt_file": prompt_rel,
            "system_prompt_sha256": prompt_sha,
        },
        "models": {
            "target_model": target_entry["snapshot"],
            "target_params": dict(target_entry["params"]),
            "user_simulator": sim_entry["snapshot"],
            "simulator_params": dict(sim_entry["params"]),
        },
        "protocol": {
            "k": int(k),
            "n_trials": int(n_trials),
            "max_turns": int(guard["max_turns"]),
            "request_timeout_sec": guard["request_timeout_sec"],
            "max_retries": int(guard["max_retries"]),
            "hard_budget_cap_usd_n21_n23": budget_cap,
        },
        "baseline_metrics": {
            "pass_1": round(float(rel["pass_1"]), 4),
            "ci_95_pass_1_wilson": [round(float(x), 4) for x in rel["pass_1_wilson_ci"]],
            "pass_k": round(float(rel["pass_k"]), 4),
            "ci_95_pass_k": [round(float(x), 4) for x in rel["pass_k_bootstrap_ci"]],
            "cost_per_solved_task_usd": round(float(econ["cost_per_solved_task_usd"]), 4),
            "latency_per_solved_task_sec": round(float(econ["latency_per_solved_task_sec"]), 2),
            "p50_latency_sec": round(float(econ["p50_latency_sec"]), 2),
            "p95_latency_sec": round(float(econ["p95_latency_sec"]), 2),
            "eval_overhead_usd": round(float(econ["eval_overhead_usd"]), 4),
            "full_run_cost_usd": round(float(econ["full_run_cost_usd"]), 4),
        },
        "environment": {
            "python": lock["python"],
            "requirements_lock_sha256": sha256_file(lock_path),
            "packages": dict(lock["packages"]),
        },
    }


def validate_manifest(m: dict) -> list[str]:
    """Gate 4 checks. Return problems (empty == OK):
      * team_name set and not a template placeholder (contains '<' or '>');
      * frozen_at parses as ISO-8601 WITH a timezone offset;
      * benchmark.repo_commit_sha and harness.git_commit_sha are 40 lowercase hex;
        benchmark.task_ids_sha256 and harness.system_prompt_sha256 are 64 lowercase hex;
      * models.target_model / models.user_simulator present and contain neither 'latest' nor 'preview';
      * protocol: 1 <= k <= n_trials (ints) and hard_budget_cap_usd_n21_n23 > 0;
      * baseline_metrics: pass_1, pass_k in [0, 1]; ci_95_pass_k = [lo, hi] with lo <= pass_k <= hi;
        cost/latency/overhead values >= 0;
      * every audit_exclusions entry has id and reason in {Ambiguous-Instruction, Checker-Bug}.
      * harness.dirty is not True: a manifest frozen from uncommitted harness changes is not reproducible.
    """
    problems: list[str] = []
    if not isinstance(m, dict):
        return ["manifest must be a mapping"]

    def _is_int(v) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    def _is_num(v) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v)

    team = m.get("team_name")
    if not isinstance(team, str) or not team.strip() or "<" in team or ">" in team:
        problems.append(f"invalid team_name: {team!r}")

    frozen_at = m.get("frozen_at")
    if not isinstance(frozen_at, str):
        problems.append("missing or non-string frozen_at")
    else:
        try:
            dt = datetime.fromisoformat(frozen_at)
            if dt.tzinfo is None or dt.utcoffset() is None:
                problems.append(f"frozen_at lacks timezone offset: {frozen_at!r}")
        except ValueError:
            problems.append(f"frozen_at is not valid ISO-8601: {frozen_at!r}")

    bench = m.get("benchmark")
    if not isinstance(bench, dict):
        problems.append("missing 'benchmark' section")
    else:
        if not (isinstance(bench.get("repo_commit_sha"), str) and SHA1_RE.match(bench["repo_commit_sha"])):
            problems.append(f"invalid benchmark.repo_commit_sha: {bench.get('repo_commit_sha')!r}")
        if not (isinstance(bench.get("task_ids_sha256"), str) and SHA256_RE.match(bench["task_ids_sha256"])):
            problems.append(f"invalid benchmark.task_ids_sha256: {bench.get('task_ids_sha256')!r}")
        excls = bench.get("audit_exclusions")
        if not isinstance(excls, list):
            problems.append("benchmark.audit_exclusions must be a list")
        else:
            for idx, entry in enumerate(excls):
                if not isinstance(entry, dict):
                    problems.append(f"benchmark.audit_exclusions[{idx}] is not a dict")
                    continue
                if not isinstance(entry.get("id"), str) or not entry["id"].strip():
                    problems.append(f"benchmark.audit_exclusions[{idx}] missing valid id")
                if entry.get("reason") not in {"Ambiguous-Instruction", "Checker-Bug"}:
                    problems.append(f"benchmark.audit_exclusions[{idx}] invalid reason: {entry.get('reason')!r}")

    harn = m.get("harness")
    if not isinstance(harn, dict):
        problems.append("missing 'harness' section")
    else:
        if not (isinstance(harn.get("git_commit_sha"), str) and SHA1_RE.match(harn["git_commit_sha"])):
            problems.append(f"invalid harness.git_commit_sha: {harn.get('git_commit_sha')!r}")
        if not (isinstance(harn.get("system_prompt_sha256"), str) and SHA256_RE.match(harn["system_prompt_sha256"])):
            problems.append(f"invalid harness.system_prompt_sha256: {harn.get('system_prompt_sha256')!r}")
        if harn.get("dirty") is True:
            problems.append("harness.dirty is True: cannot freeze manifest from uncommitted harness changes")

    models = m.get("models")
    if not isinstance(models, dict):
        problems.append("missing 'models' section")
    else:
        for key in ("target_model", "user_simulator"):
            val = models.get(key)
            if not isinstance(val, str) or not val.strip():
                problems.append(f"missing models.{key}")
            elif "latest" in val.lower() or "preview" in val.lower():
                problems.append(f"models.{key} must be a pinned snapshot (not latest/preview): {val!r}")

    proto = m.get("protocol")
    if not isinstance(proto, dict):
        problems.append("missing 'protocol' section")
    else:
        kv, nv, cap = proto.get("k"), proto.get("n_trials"), proto.get("hard_budget_cap_usd_n21_n23")
        if not (_is_int(kv) and _is_int(nv) and 1 <= kv <= nv):
            problems.append(f"protocol requires ints 1 <= k <= n_trials, got k={kv!r}, n_trials={nv!r}")
        if not (_is_num(cap) and cap > 0):
            problems.append(f"protocol.hard_budget_cap_usd_n21_n23 must be > 0, got {cap!r}")

    bm = m.get("baseline_metrics")
    if not isinstance(bm, dict):
        problems.append("missing 'baseline_metrics' section")
    else:
        p1, pk = bm.get("pass_1"), bm.get("pass_k")
        if not (_is_num(p1) and 0.0 <= p1 <= 1.0):
            problems.append(f"baseline_metrics.pass_1 out of [0, 1]: {p1!r}")
        if not (_is_num(pk) and 0.0 <= pk <= 1.0):
            problems.append(f"baseline_metrics.pass_k out of [0, 1]: {pk!r}")
        ci = bm.get("ci_95_pass_k")
        if not (isinstance(ci, (list, tuple)) and len(ci) == 2 and _is_num(ci[0]) and _is_num(ci[1])):
            problems.append(f"baseline_metrics.ci_95_pass_k invalid: {ci!r}")
        elif _is_num(pk) and not (0.0 <= ci[0] <= pk <= ci[1] <= 1.0):
            problems.append(f"baseline_metrics.ci_95_pass_k {ci!r} does not bracket pass_k={pk!r}")
        for key in ("cost_per_solved_task_usd", "latency_per_solved_task_sec", "p95_latency_sec", "eval_overhead_usd"):
            val = bm.get(key)
            if not (_is_num(val) and val >= 0):
                problems.append(f"baseline_metrics.{key} must be >= 0, got {val!r}")

    return problems


def write_manifest(m: dict, path: Path) -> None:
    problems = validate_manifest(m)
    if problems:
        raise ValueError("manifest invalid:\n - " + "\n - ".join(problems))
    path.write_text("# Frozen baseline contract — Milestone C-M1. Do NOT edit by hand after the freeze.\n"
                    + yaml.safe_dump(m, sort_keys=False, allow_unicode=True), encoding="utf-8")
