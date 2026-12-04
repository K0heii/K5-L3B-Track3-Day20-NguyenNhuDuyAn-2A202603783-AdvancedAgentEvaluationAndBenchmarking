"""Block 1 — Audit the 60-trajectory calibration slice.

Input : calibration/retail_60_trajectories.jsonl  (scored by the LEGACY v0.2.4 projection checker!)
        calibration/peer_audit_6.csv               (teammate B's double-audit of 6 trajectories = 10%)
Output: reports/audit_60_trajectories.csv, reports/audit_label_stats.csv, reports/audit_adjudication.csv,
        reports/audit_exclusions.json, slices/retail_dev_clean_task_ids.json

Labelling contract (ONE root-cause label per trajectory, first matching rule in this precedence wins):

  1. Env-Flake            (a) the trajectory started from a dirty DB: initial_db_hash != hash of a fresh DB, or
                          (b) a TOOL message whose content starts with "Error:" contains an infra marker
                              AND the strict re-check of the trajectory is a FAIL.
  2. Simulator-Drift      any of: (a) a USER message mentions an order id (regex) that does not belong to the
                          task's user in the fresh DB; (b) a USER message contains a persona-break marker;
                          (c) premature stop: the last user message contains the stop token and the last
                          assistant message BEFORE it does not contain a closing marker (or there is none).
  3. Ambiguous-Instruction  TASK-level. Consider the task's trajectories that are not (1)/(2). If at least one of
                          them has a USER message with an uncertainty marker AND their strict replayed end-state
                          hashes take >= 2 distinct values, all of them are Ambiguous-Instruction.
  4. Checker-Bug          (a) TASK-level: the golden answer is invalid (see ``golden_problems``), or
                          (b) the legacy reward (``checker.reward``) disagrees with the strict re-check.
  5. Valid                otherwise.

Actions: Valid->Keep, Ambiguous-Instruction->Exclude, Simulator-Drift->Flag, Env-Flake->Rerun,
         Checker-Bug->Exclude when the golden is invalid, otherwise "Patch Checker" (the pinned v0.3.1 strict
         checker already fixes the legacy false positive, so the task stays).
"""
from __future__ import annotations

import random
import re
import statistics
from collections import Counter, defaultdict

from benchmarks.tau2_bench_lite import (RetailEnv, WRITE_TOOLS, end_state_hash, fresh_db_hash, golden_final_db,
                                        load_fresh_db, load_tasks)

from .common import (AUDIT_LABELS, CALIBRATION, CONFIG, REPORTS, SLICES, load_yaml, read_csv, read_jsonl,
                     tool_calls_with_results, tool_messages, user_messages, write_csv, write_json)
from .policy_rules import ALLOWED_CANCEL_REASONS, check_action

AUDIT_COLUMNS = ["trajectory_id", "task_id", "raw_status", "audit_label", "action", "evidence_note",
                 "triage_priority", "strict_status"]


# ----------------------------------------------------------------------------------------- re-check
def successful_write_calls(traj: dict) -> list[dict]:
    """Write tool calls (name in WRITE_TOOLS) whose LOGGED result does not start with "Error", in order.
    A call that errored (bad args, 429, timeout...) never touched the DB and must not be replayed."""
    return [
        tc for tc, res in tool_calls_with_results(traj)
        if tc.get("name") in WRITE_TOOLS and not res.startswith("Error")
    ]


def replay_end_state_hash(traj: dict) -> str:
    """Strict end-state hash obtained by replaying the successful write calls on a FRESH environment."""
    env = RetailEnv()
    for tc in successful_write_calls(traj):
        env.call(tc["name"], tc["arguments"])
    return end_state_hash(env.db)


def golden_problems(task: dict) -> list[str]:
    """Why the golden answer of ``task`` is invalid ([] if it is valid).

    * replay the golden actions in order on a fresh RetailEnv; BEFORE each action run
      ``check_action(env.db, name, arguments)``; every violation -> "golden <name> violates <rule>"
    * every intent that carries an explicit ``order_id`` must be served by a golden write action on that same
      order_id — except a cancel intent whose reason is not allowed (correct answer = refuse);
      otherwise -> "no golden action on <order_id> requested by the user"
    """
    problems: list[str] = []
    env = RetailEnv()
    served_orders: set[str] = set()
    for action in task.get("golden_actions", []):
        name = action["name"]
        args = action["arguments"]
        for rule in check_action(env.db, name, args):
            problems.append(f"golden {name} violates {rule}")
        env.call(name, args)
        if name in WRITE_TOOLS and "order_id" in args:
            served_orders.add(args["order_id"])

    for intent in task.get("intents", []):
        oid = intent.get("order_id")
        if not oid:
            continue
        if intent.get("type") == "cancel" and intent.get("reason") not in ALLOWED_CANCEL_REASONS:
            continue
        if oid not in served_orders:
            problems.append(f"no golden action on {oid} requested by the user")

    return problems


# ---------------------------------------------------------------------------------------- detectors
def env_flake_evidence(traj: dict, strict_pass: bool, fresh_hash: str, rules: dict) -> str | None:
    """Rule 1. Return a short evidence string or None."""
    init_hash = traj.get("initial_db_hash", "")
    if init_hash != fresh_hash:
        return f"dirty initial DB ({init_hash[:12]} != fresh {fresh_hash[:12]})"
    if not strict_pass:
        markers = [m.lower() for m in rules["infra_markers"]]
        for msg in tool_messages(traj):
            content = msg.get("content", "")
            if content.startswith("Error:"):
                low = content.lower()
                for mk in markers:
                    if mk in low:
                        return f"infra error ({mk}) in tool {msg.get('name', '?')} caused strict fail: {content[:80]}"
    return None


def sim_drift_evidence(traj: dict, task: dict, fresh_db: dict, rules: dict) -> str | None:
    """Rule 2. Return a short evidence string or None."""
    owned_orders = set(fresh_db["users"][task["user_id"]]["orders"])
    order_re = re.compile(rules["order_id_regex"])
    for txt in user_messages(traj):
        for oid in order_re.findall(txt):
            if oid not in owned_orders:
                return f"user simulator hallucinated order_id {oid} not owned by {task['user_id']}"

    persona_markers = [m.lower() for m in rules["persona_break_markers"]]
    for txt in user_messages(traj):
        low = txt.lower()
        for mk in persona_markers:
            if mk in low:
                return f"simulator persona break marker {mk!r} in user message"

    msgs = traj["messages"]
    user_indices = [i for i, m in enumerate(msgs) if m.get("role") == "user"]
    if user_indices:
        last_u_idx = user_indices[-1]
        stop_tok = rules["stop_token"]
        if stop_tok in msgs[last_u_idx].get("content", ""):
            prev_assts = [m for m in msgs[:last_u_idx] if m.get("role") == "assistant"]
            if not prev_assts:
                return f"premature stop ({stop_tok}) with no preceding assistant message"
            last_asst_low = (prev_assts[-1].get("content") or "").lower()
            if not any(mk.lower() in last_asst_low for mk in rules["closing_markers"]):
                return f"premature stop ({stop_tok}) without closing marker in preceding assistant turn"
    return None


def has_uncertainty(traj: dict, rules: dict) -> bool:
    return any(mk in txt.lower() for txt in user_messages(traj) for mk in rules["uncertainty_markers"])


# ------------------------------------------------------------------------------------------- triage
def robust_z(values: list[float]) -> list[float]:
    """Modified z-score (Iglewicz & Hoaglin): 0.6745 * (x - median) / MAD, MAD = median(|x - median|).
    If MAD == 0 return all zeros."""
    if not values:
        return []
    med = statistics.median(values)
    mad = statistics.median(abs(x - med) for x in values)
    if mad == 0:
        return [0.0] * len(values)
    return [0.6745 * (x - med) / mad for x in values]


def triage(trajs: list[dict], rules: dict) -> dict[str, int]:
    """Priority per trajectory_id:
      1 = raw_status fail (read 100%)
      2 = suspicious pass: user turns (= number of USER messages) <= suspicious_max_user_turns, OR no successful
          write call, OR |robust z| of total agent tokens (input + output) > robust_z_threshold. The z-scores are
          computed over ALL trajectories of the slice.
      3 = random sample of the remaining passes: ``random.Random(seed).sample(sorted(remaining_ids), k)``
          (k = min(random_sample_size, len(remaining)))
      4 = remaining passes (covered by the automated rules only)
    """
    tcfg = rules["triage"]
    totals = [t["agent_tokens"]["input"] + t["agent_tokens"]["output"] for t in trajs]
    zscores = robust_z(totals)

    prio: dict[str, int] = {}
    remaining: list[str] = []
    for t, z in zip(trajs, zscores):
        tid = t["trajectory_id"]
        if t["raw_status"] == "fail":
            prio[tid] = 1
        elif (
            len(user_messages(t)) <= tcfg["suspicious_max_user_turns"]
            or len(successful_write_calls(t)) == 0
            or abs(z) > tcfg["robust_z_threshold"]
        ):
            prio[tid] = 2
        else:
            remaining.append(tid)

    k = min(tcfg["random_sample_size"], len(remaining))
    sampled = set(random.Random(tcfg["random_seed"]).sample(sorted(remaining), k))
    for tid in remaining:
        prio[tid] = 3 if tid in sampled else 4
    return prio


# ------------------------------------------------------------------------------------------ labelling
def label_trajectories(trajs: list[dict], tasks: dict, rules: dict) -> list[dict]:
    """Apply the labelling contract (module docstring). Return one row per trajectory with the keys of
    AUDIT_COLUMNS, in the input order. ``raw_status``/``strict_status`` are "pass"/"fail".
    ``evidence_note`` must be non-empty for every label and must say WHY (ids, hashes, markers...)."""
    fresh_hash, fresh_db = fresh_db_hash(), load_fresh_db()
    prio = triage(trajs, rules)
    golden_hash, golden_bad = {}, {}
    for tid in {t["task_id"] for t in trajs}:
        golden_hash[tid] = end_state_hash(golden_final_db(tasks[tid]))
        golden_bad[tid] = golden_problems(tasks[tid])

    rows, info = [], {}
    for t in trajs:
        traj_id = t["trajectory_id"]
        task_id = t["task_id"]
        replayed = replay_end_state_hash(t)
        strict_pass = replayed == golden_hash[task_id]
        env_ev = env_flake_evidence(t, strict_pass, fresh_hash, rules)
        sim_ev = sim_drift_evidence(t, tasks[task_id], fresh_db, rules)
        info[traj_id] = {
            "replayed": replayed,
            "strict_pass": strict_pass,
            "env_ev": env_ev,
            "sim_ev": sim_ev,
            "unc": has_uncertainty(t, rules),
        }

    clean_by_task: dict[str, list[dict]] = defaultdict(list)
    for t in trajs:
        d = info[t["trajectory_id"]]
        if d["env_ev"] is None and d["sim_ev"] is None:
            clean_by_task[t["task_id"]].append(t)

    ambiguous_tasks: dict[str, str] = {}
    for task_id, grp in clean_by_task.items():
        distinct_hashes = {info[t["trajectory_id"]]["replayed"] for t in grp}
        if any(info[t["trajectory_id"]]["unc"] for t in grp) and len(distinct_hashes) >= 2:
            ambiguous_tasks[task_id] = (
                f"task {task_id} has user uncertainty marker and {len(distinct_hashes)} distinct "
                f"replayed end states across non-flake/non-drift trajectories"
            )

    for t in trajs:
        traj_id = t["trajectory_id"]
        task_id = t["task_id"]
        d = info[traj_id]
        strict_pass = d["strict_pass"]
        legacy_reward = int(t["checker"]["reward"])

        if d["env_ev"] is not None:
            label, action, evidence = "Env-Flake", "Rerun", d["env_ev"]
        elif d["sim_ev"] is not None:
            label, action, evidence = "Simulator-Drift", "Flag", d["sim_ev"]
        elif task_id in ambiguous_tasks:
            label, action, evidence = "Ambiguous-Instruction", "Exclude", ambiguous_tasks[task_id]
        elif golden_bad[task_id]:
            label, action, evidence = "Checker-Bug", "Exclude", "; ".join(golden_bad[task_id])
        elif legacy_reward != int(strict_pass):
            label, action = "Checker-Bug", "Patch Checker"
            evidence = (
                f"legacy reward={legacy_reward} disagrees with strict_pass={int(strict_pass)} "
                f"(replayed {d['replayed'][:12]} vs golden {golden_hash[task_id][:12]})"
            )
        else:
            label, action = "Valid", "Keep"
            evidence = (
                f"strict re-check agrees with legacy reward={legacy_reward} "
                f"(replayed {d['replayed'][:12]})"
            )

        rows.append({
            "trajectory_id": traj_id,
            "task_id": task_id,
            "raw_status": t["raw_status"],
            "audit_label": label,
            "action": action,
            "evidence_note": evidence,
            "triage_priority": prio[traj_id],
            "strict_status": "pass" if strict_pass else "fail",
        })
    return rows


# --------------------------------------------------------------------------------------- adjudication
def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters over the same items. p_o = observed agreement,
    p_e = sum over labels of p_a(label) * p_b(label). If p_e == 1 return 1.0."""
    if len(a) != len(b) or not a:
        raise ValueError("a and b must be non-empty sequences of equal length")
    n = len(a)
    p_o = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    p_e = sum((ca[lbl] / n) * (cb[lbl] / n) for lbl in set(ca) | set(cb))
    if p_e == 1.0:
        return 1.0
    return (p_o - p_e) / (1.0 - p_e)


def adjudicate(rows: list[dict], peer: list[dict]) -> tuple[list[dict], list[dict], float]:
    """Merge teammate B's labels for the double-audited trajectories.

    Rule: agree -> keep; disagree and EITHER says Ambiguous-Instruction -> Ambiguous-Instruction (action Exclude,
    evidence prefixed "adjudicated: expert unsure;"); otherwise keep the primary (evidence-backed) label.
    Returns (updated rows [new list, same order], adjudication rows, kappa computed on the ORIGINAL labels).
    Adjudication row keys: trajectory_id, primary_label, peer_label, final_label, rule
    (rule in {"agree", "ambiguity-wins", "evidence-wins"}).
    """
    updated = [dict(r) for r in rows]
    by_id = {r["trajectory_id"]: r for r in updated}

    primary_orig = [by_id[p["trajectory_id"]]["audit_label"] for p in peer]
    peer_labels = [p["audit_label"] for p in peer]
    kappa = cohen_kappa(primary_orig, peer_labels)

    adj_rows: list[dict] = []
    for p in peer:
        tid = p["trajectory_id"]
        row = by_id[tid]
        prim = row["audit_label"]
        other = p["audit_label"]
        if prim == other:
            final_label = prim
            rule = "agree"
        elif prim == "Ambiguous-Instruction" or other == "Ambiguous-Instruction":
            final_label = "Ambiguous-Instruction"
            rule = "ambiguity-wins"
            row["audit_label"] = "Ambiguous-Instruction"
            row["action"] = "Exclude"
            row["evidence_note"] = f"adjudicated: expert unsure; {row['evidence_note']}"
        else:
            final_label = prim
            rule = "evidence-wins"
        adj_rows.append({
            "trajectory_id": tid,
            "primary_label": prim,
            "peer_label": other,
            "final_label": final_label,
            "rule": rule,
        })

    return updated, adj_rows, kappa


def exclusions(rows: list[dict]) -> list[dict]:
    """Task-level exclusion log: every task with at least one row whose action is 'Exclude'.
    reason = "Ambiguous-Instruction" if any of those rows is Ambiguous-Instruction else "Checker-Bug".
    Each entry: {"id": task_id, "reason": ..., "trajectories": sorted ids of the Exclude rows}. Sorted by id."""
    by_task: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r["action"] == "Exclude":
            by_task[r["task_id"]].append(r)

    out: list[dict] = []
    for task_id in sorted(by_task):
        grp = by_task[task_id]
        reason = (
            "Ambiguous-Instruction"
            if any(r["audit_label"] == "Ambiguous-Instruction" for r in grp)
            else "Checker-Bug"
        )
        out.append({
            "id": task_id,
            "reason": reason,
            "trajectories": sorted(r["trajectory_id"] for r in grp),
        })
    return out


def label_stats(rows: list[dict]) -> list[dict]:
    n = len(rows)
    c = Counter(r["audit_label"] for r in rows)
    return [{"audit_label": l, "count": c[l], "share": round(c[l] / n, 4)} for l in AUDIT_LABELS]


def run_block1() -> dict:
    rules = load_yaml(CONFIG / "audit_rules.yaml")
    trajs = read_jsonl(CALIBRATION / "retail_60_trajectories.jsonl")
    tasks = load_tasks()
    rows = label_trajectories(trajs, tasks, rules)
    rows, adj, kappa = adjudicate(rows, read_csv(CALIBRATION / "peer_audit_6.csv"))
    excl = exclusions(rows)
    write_csv(REPORTS / "audit_60_trajectories.csv", rows, AUDIT_COLUMNS)
    write_csv(REPORTS / "audit_label_stats.csv", label_stats(rows), ["audit_label", "count", "share"])
    write_csv(REPORTS / "audit_adjudication.csv", adj,
              ["trajectory_id", "primary_label", "peer_label", "final_label", "rule"])
    write_json(REPORTS / "audit_exclusions.json", {"cohen_kappa_double_audit": round(kappa, 4), "exclusions": excl})
    dev = read_json_ids(SLICES / "retail_dev_task_ids.json")
    excluded = {e["id"] for e in excl}
    write_json(SLICES / "retail_dev_clean_task_ids.json",
               {"slice": "retail_dev_clean", "benchmark": "tau2-bench-retail", "derived_from": "retail_dev_task_ids.json",
                "excluded": sorted(excluded), "task_ids": [t for t in dev if t not in excluded]})
    return {"rows": rows, "kappa": kappa, "exclusions": excl}


def read_json_ids(path) -> list[str]:
    import json
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["task_ids"] if isinstance(data, dict) else data
