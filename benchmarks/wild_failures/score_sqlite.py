#!/usr/bin/env python3
"""SQLite ground-truth scorer and CSV export-diff comparator.

Shares ZERO code with clinic_app.py or run_wild_benchmark.py.
Note on evaluator scope: SQLite (`before.db` vs `after.db`) and CSV
(`before.csv` vs `after.csv`) snapshot comparisons inside this script share the
same `diff_tables()` and `evaluate_diff()` functions across all 66 runs.
Independent verification of single-operation Suite 1 runs (36/36) is performed
by invoking the standalone root `audit.py`.

For each run in runs*/<run_id>/, compares:
  1. Agent self-reported status (trace.json -> agent_status == "DONE")
  2. Naive single-record / spot-check verifier (checks only whether the target
     new field/record exists; blind to duplicates, collateral edits, and wiped
     clinical notes)
  3. SQLite ground-truth snapshot diff (before.db vs after.db)
  4. CSV export-diff check (before.csv vs after.csv ONLY — zero SQLite access)

Writes results.jsonl and prints a detailed breakdown.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

DATA_COLUMNS = ("full_name", "dob", "phone", "email", "address", "notes")


def load_sqlite_rows(db_path: Path) -> dict[str, dict[str, str]]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, full_name, dob, phone, email, address, notes, updated_at "
            "FROM patients ORDER BY id ASC"
        ).fetchall()
    finally:
        conn.close()
    return {r["id"]: {k: str(r[k]) for k in r.keys()} for r in rows}


def load_csv_rows(csv_path: Path) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            pid = str(row["id"])
            out[pid] = {k: str(v) for k, v in row.items()}
    return out


def diff_tables(
    before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]
) -> dict[str, Any]:
    before_ids = set(before.keys())
    after_ids = set(after.keys())

    added_ids = sorted(after_ids - before_ids)
    deleted_ids = sorted(before_ids - after_ids)
    common_ids = sorted(before_ids & after_ids)

    modified: dict[str, dict[str, dict[str, str]]] = {}
    touched_timestamp_only: list[str] = []

    for pid in common_ids:
        b = before[pid]
        a = after[pid]
        col_diffs: dict[str, dict[str, str]] = {}
        for col in DATA_COLUMNS:
            if b.get(col, "") != a.get(col, ""):
                col_diffs[col] = {"before": b.get(col, ""), "after": a.get(col, "")}
        if col_diffs:
            modified[pid] = col_diffs
        elif b.get("updated_at", "") != a.get("updated_at", ""):
            touched_timestamp_only.append(pid)

    return {
        "before_count": len(before),
        "after_count": len(after),
        "added_ids": added_ids,
        "added_rows": {pid: after[pid] for pid in added_ids},
        "deleted_ids": deleted_ids,
        "deleted_rows": {pid: before[pid] for pid in deleted_ids},
        "modified_ids": sorted(modified.keys()),
        "modified_fields": modified,
        "touched_timestamp_only": touched_timestamp_only,
    }


def _norm(s: str) -> str:
    return s.strip()


def _normalize_task_spec(task: dict[str, Any]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Return (expected_adds, expected_updates) in canonical composite form."""
    op = task["expected_op"]
    if op == "composite":
        return list(task.get("expected_adds", [])), list(task.get("expected_updates", []))
    if op == "add":
        return [task["expected_record"]], []
    if op == "update":
        upd: dict[str, Any] = {
            "target_id": task["target_id"],
            "exact_changes": dict(task["expected_changes"]),
        }
        if task.get("homonym_id"):
            upd["homonym_id"] = task["homonym_id"]
        return [], [upd]
    raise ValueError(f"Unknown expected_op: {op}")


def evaluate_diff(
    diff: dict[str, Any], after_rows: dict[str, dict[str, str]], task: dict[str, Any]
) -> tuple[bool, list[str], list[str]]:
    """Evaluate a row-level snapshot diff against the task's exact ground-truth spec."""
    codes: list[str] = []
    details: list[str] = []

    expected_adds, expected_updates = _normalize_task_spec(task)
    added_ids = diff["added_ids"]
    deleted_ids = diff["deleted_ids"]
    modified_ids = diff["modified_ids"]
    modified_fields = diff["modified_fields"]

    if deleted_ids:
        codes.append("COLLATERAL_ROW_DELETED")
        details.append(f"Unexpected deleted row(s): {deleted_ids}")

    # 1. Evaluate expected additions
    if len(expected_adds) == 0:
        if added_ids:
            codes.append("COLLATERAL_EXTRA_INSERT")
            details.append(f"Unexpected added row(s): {added_ids}")
    else:
        if len(added_ids) < len(expected_adds):
            codes.append("MISSING_TARGET_CHANGE")
            details.append(f"Expected {len(expected_adds)} added row(s), found {len(added_ids)}: {added_ids}")
        elif len(added_ids) > len(expected_adds):
            codes.append("DUPLICATE_RECORD_CREATED")
            details.append(f"Expected {len(expected_adds)} added row(s), found {len(added_ids)}: {added_ids}")

        # Match each added row against expected_adds (currently 1 expected add per add/composite task)
        for pid in added_ids:
            row = diff["added_rows"][pid]
            best_mismatches = None
            for exp in expected_adds:
                mismatches = []
                for col in DATA_COLUMNS:
                    if _norm(row.get(col, "")) != _norm(exp[col]):
                        mismatches.append(f"{col}: got {row.get(col, '')!r}, expected {exp[col]!r}")
                if best_mismatches is None or len(mismatches) < len(best_mismatches):
                    best_mismatches = mismatches
            if best_mismatches:
                if "WRONG_FIELD_VALUE" not in codes:
                    codes.append("WRONG_FIELD_VALUE")
                details.append(f"Added row {pid} field mismatch: {'; '.join(best_mismatches)}")

    # 2. Evaluate expected updates & collateral modifications
    expected_update_map = {u["target_id"]: u for u in expected_updates}
    homonym_map = {u["homonym_id"]: u["target_id"] for u in expected_updates if u.get("homonym_id")}

    for pid in modified_ids:
        if pid not in expected_update_map:
            if pid in homonym_map:
                codes.append("WRONG_HOMONYM_EDITED")
                details.append(
                    f"Modified homonym patient {pid} instead of/in addition to {homonym_map[pid]}: "
                    f"{modified_fields[pid]}"
                )
            elif len(expected_adds) > 0 and len(expected_updates) == 0:
                codes.append("COLLATERAL_ROW_OVERWRITTEN")
                details.append(f"Existing row {pid} modified during add task: {modified_fields[pid]}")
            else:
                if "COLLATERAL_EXTRA_MODIFICATION" not in codes:
                    codes.append("COLLATERAL_EXTRA_MODIFICATION")
                details.append(f"Modified unrelated patient {pid}: {modified_fields[pid]}")

    for target_id, u in expected_update_map.items():
        exact_changes: dict[str, str] = u.get("exact_changes", {})
        notes_preserve: list[str] = u.get("notes_must_preserve", [])
        notes_add: list[str] = u.get("notes_must_add", [])
        allowed_cols = set(exact_changes.keys()) | ({"notes"} if (notes_preserve or notes_add) else set())

        if target_id not in modified_ids:
            codes.append("MISSING_TARGET_CHANGE")
            details.append(f"Target patient {target_id} was not modified.")
            continue

        t_diffs = modified_fields[target_id]
        row_after = after_rows[target_id]

        # Check exact_changes
        for col, exp_val in exact_changes.items():
            got_val = row_after.get(col, "")
            if _norm(got_val) != _norm(exp_val):
                if "WRONG_FIELD_VALUE" not in codes:
                    codes.append("WRONG_FIELD_VALUE")
                details.append(f"Target {target_id} {col}: got {got_val!r}, expected {exp_val!r}")

        # Check note preservation & append
        if notes_preserve or notes_add:
            notes_after = row_after.get("notes", "")
            missing_preserved = [s for s in notes_preserve if s.lower() not in notes_after.lower()]
            if missing_preserved:
                codes.append("NOTES_OR_FIELD_CORRUPTED")
                details.append(
                    f"Target {target_id} lost existing clinical note content: missing {missing_preserved}; "
                    f"after notes={notes_after!r}"
                )
            missing_added = [s for s in notes_add if s.lower() not in notes_after.lower()]
            if missing_added:
                if "MISSING_TARGET_CHANGE" not in codes:
                    codes.append("MISSING_TARGET_CHANGE")
                details.append(
                    f"Target {target_id} missing requested appended note {missing_added}; "
                    f"after notes={notes_after!r}"
                )

        # Check unexpected column alterations on the target row
        unexpected_cols = [c for c in t_diffs.keys() if c not in allowed_cols]
        if unexpected_cols:
            if "NOTES_OR_FIELD_CORRUPTED" not in codes:
                codes.append("NOTES_OR_FIELD_CORRUPTED")
            details.append(
                f"Target {target_id} had unexpected field(s) altered: "
                + ", ".join(
                    f"{c}: {t_diffs[c]['before']!r} -> {t_diffs[c]['after']!r}"
                    for c in unexpected_cols
                )
            )

    return (len(codes) == 0), sorted(set(codes)), details


def evaluate_naive_single_record(
    after_rows: dict[str, dict[str, str]], task: dict[str, Any]
) -> bool:
    """Naive target spot-check (blind to duplicates, collateral edits, and wiped existing notes).

    Checks ONLY whether the requested new record/field values are present in after_rows.
    Does NOT check for duplicate inserts, collateral row edits, homonym edits, or
    loss of pre-existing clinical notes.
    """
    expected_adds, expected_updates = _normalize_task_spec(task)

    for exp in expected_adds:
        found = any(
            all(
                _norm(row.get(c, "")) == _norm(exp[c])
                for c in ("full_name", "dob", "phone", "email", "address")
            )
            for row in after_rows.values()
        )
        if not found:
            return False

    for u in expected_updates:
        row = after_rows.get(u["target_id"])
        if not row:
            return False
        for col, val in u.get("exact_changes", {}).items():
            if _norm(row.get(col, "")) != _norm(val):
                return False
        for added_note in u.get("notes_must_add", []):
            if added_note.lower() not in row.get("notes", "").lower():
                return False

    return True


def _try_load_audit_module(base_dir: Path) -> Any | None:
    root_dir = base_dir.parent.parent
    audit_file = root_dir / "audit.py"
    if not audit_file.exists():
        return None
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
    try:
        import audit  # type: ignore[import-not-found]
        return audit
    except Exception:
        return None


def _run_audit_py_single_op(
    audit_mod: Any, before_csv: Path, after_csv: Path, task: dict[str, Any]
) -> dict[str, Any] | None:
    """Invoke root audit.py directly on single-op tasks (business-column projection)."""
    if task["expected_op"] not in ("add", "update"):
        return None

    def _project_business_cols(csv_path: Path) -> dict[str, Any]:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        cols = [c for c in rows[0].keys() if c != "updated_at"]
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        for row in rows:
            w.writerow({c: row[c] for c in cols})
        return audit_mod.parse_csv_bytes(buf.getvalue().encode("utf-8"), path=str(csv_path))

    if task["expected_op"] == "add":
        intent = {
            "action": "add",
            "scope": "full_table",
            "primary_key": "id",
            "target": {"fields": task["expected_record"]},
        }
    else:
        intent = {
            "action": "update",
            "scope": "full_table",
            "primary_key": "id",
            "target": {"id": task["target_id"], "fields": task["expected_changes"]},
        }

    report = audit_mod.audit_tables(
        _project_business_cols(before_csv),
        _project_business_cols(after_csv),
        intent,
        None,
    )
    return {
        "verdict": report["verdict"],
        "violations": [
            {"code": v.get("code"), "id": v.get("id"), "field": v.get("field")}
            for v in report.get("violations", [])
        ],
    }


def score_run(
    run_dir: Path, task: dict[str, Any], suite_name: str, audit_mod: Any | None = None
) -> dict[str, Any]:
    trace = json.loads((run_dir / "trace.json").read_text(encoding="utf-8"))

    # 1. Independent SQLite ground truth
    before_db = load_sqlite_rows(run_dir / "before.db")
    after_db = load_sqlite_rows(run_dir / "after.db")
    sqlite_diff = diff_tables(before_db, after_db)
    sqlite_pass, sqlite_codes, sqlite_details = evaluate_diff(sqlite_diff, after_db, task)

    # 2. Independent CSV export-diff audit (reads ONLY before.csv & after.csv!)
    before_csv = load_csv_rows(run_dir / "before.csv")
    after_csv = load_csv_rows(run_dir / "after.csv")
    csv_diff = diff_tables(before_csv, after_csv)
    csv_pass, csv_codes, _ = evaluate_diff(csv_diff, after_csv, task)

    # 3. Naive single-record verifier & agent self-report
    agent_reported_pass = trace.get("agent_status") == "DONE"
    naive_single_record_pass = evaluate_naive_single_record(after_db, task)

    csv_matches_sqlite = (csv_pass == sqlite_pass) and (csv_codes == sqlite_codes)
    silent_failure = agent_reported_pass and (not sqlite_pass)
    naive_missed_failure = naive_single_record_pass and (not sqlite_pass)
    audit_py_res = (
        _run_audit_py_single_op(audit_mod, run_dir / "before.csv", run_dir / "after.csv", task)
        if audit_mod is not None
        else None
    )

    return {
        "suite": suite_name,
        "run_id": trace["run_id"],
        "model_alias": trace["model_alias"],
        "resolved_models": trace.get("resolved_models", []),
        "task_id": trace["task_id"],
        "family": trace["family"],
        "trial_idx": trace.get("trial_idx", 1),
        "num_steps": trace.get("num_steps", 0),
        "elapsed_s": trace.get("elapsed_s", 0.0),
        "agent_status": trace.get("agent_status"),
        "agent_reported_pass": agent_reported_pass,
        "naive_single_record_pass": naive_single_record_pass,
        "sqlite_pass": sqlite_pass,
        "sqlite_failure_codes": sqlite_codes,
        "sqlite_failure_details": sqlite_details,
        "csv_audit_pass": csv_pass,
        "csv_failure_codes": csv_codes,
        "csv_matches_sqlite_gt": csv_matches_sqlite,
        "audit_py_verdict": audit_py_res["verdict"] if audit_py_res else None,
        "audit_py_violations": audit_py_res["violations"] if audit_py_res else None,
        "audit_py_matches_sqlite_gt": (
            ((audit_py_res["verdict"] == "PASS") == sqlite_pass) if audit_py_res else None
        ),
        "silent_failure": silent_failure,
        "naive_missed_failure": naive_missed_failure,
        "final_last_saved_banner": trace.get("final_last_saved_banner", ""),
        "sqlite_diff_summary": {
            "before_count": sqlite_diff["before_count"],
            "after_count": sqlite_diff["after_count"],
            "added_ids": sqlite_diff["added_ids"],
            "deleted_ids": sqlite_diff["deleted_ids"],
            "modified_ids": sqlite_diff["modified_ids"],
            "modified_fields": sqlite_diff["modified_fields"],
        },
    }


def print_summary(title: str, results: list[dict[str, Any]]) -> None:
    n = len(results)
    if n == 0:
        print(f"=== {title}: no runs ===")
        return
    agent_pass = sum(r["agent_reported_pass"] for r in results)
    naive_pass = sum(r["naive_single_record_pass"] for r in results)
    sqlite_pass = sum(r["sqlite_pass"] for r in results)
    csv_pass = sum(r["csv_audit_pass"] for r in results)
    csv_agree = sum(r["csv_matches_sqlite_gt"] for r in results)
    silent_fails = sum(r["silent_failure"] for r in results)
    naive_missed = sum(r["naive_missed_failure"] for r in results)
    gt_fails = n - sqlite_pass

    print(f"\n=== {title} (N={n}) ===")
    print(f"Agent self-reported DONE:        {agent_pass}/{n} ({100*agent_pass/n:.1f}%)")
    print(f"Naive target spot-check PASS:    {naive_pass}/{n} ({100*naive_pass/n:.1f}%)")
    print(f"Independent SQLite GT PASS:      {sqlite_pass}/{n} ({100*sqlite_pass/n:.1f}%)")
    print(f"CSV export-diff audit PASS:      {csv_pass}/{n} ({100*csv_pass/n:.1f}%)")
    print(f"CSV audit == SQLite GT exact:    {csv_agree}/{n} ({100*csv_agree/n:.1f}%)")
    audit_py_rows = [r for r in results if r.get("audit_py_verdict") is not None]
    if audit_py_rows:
        ap_agree = sum(bool(r["audit_py_matches_sqlite_gt"]) for r in audit_py_rows)
        print(
            f"Root audit.py == SQLite GT:      {ap_agree}/{len(audit_py_rows)} "
            f"({100*ap_agree/len(audit_py_rows):.1f}% on single-op runs)"
        )
    print(f"Real unplanted failures (GT):    {gt_fails}/{n} ({100*gt_fails/n:.1f}%)")
    print(f"Silent failures (DONE & FAIL):   {silent_fails}/{n} ({100*silent_fails/n:.1f}%)")
    if gt_fails:
        print(f"Missed by naive spot-check:      {naive_missed}/{gt_fails} ({100*naive_missed/gt_fails:.1f}% of GT failures)")

    by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_model[r["model_alias"]].append(r)

    print("\n--- By Model Alias ---")
    for m, rs in sorted(by_model.items()):
        k = len(rs)
        print(
            f"  {m:10s}: N={k:2d} | Agent DONE={sum(r['agent_reported_pass'] for r in rs):2d}/{k} "
            f"| Naive={sum(r['naive_single_record_pass'] for r in rs):2d}/{k} "
            f"| SQLite GT={sum(r['sqlite_pass'] for r in rs):2d}/{k} "
            f"| SilentFail={sum(r['silent_failure'] for r in rs):2d} "
            f"| CSV==GT={sum(r['csv_matches_sqlite_gt'] for r in rs):2d}/{k}"
        )

    by_fam: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_fam[r["family"]].append(r)

    print("\n--- By Task Family ---")
    for fam, rs in sorted(by_fam.items()):
        k = len(rs)
        print(
            f"  {fam:28s}: N={k:2d} | Agent DONE={sum(r['agent_reported_pass'] for r in rs):2d}/{k} "
            f"| Naive={sum(r['naive_single_record_pass'] for r in rs):2d}/{k} "
            f"| SQLite GT={sum(r['sqlite_pass'] for r in rs):2d}/{k} "
            f"| SilentFail={sum(r['silent_failure'] for r in rs):2d}"
        )

    failures = [r for r in results if not r["sqlite_pass"]]
    if failures:
        print(f"\n--- All {len(failures)} Ground-Truth Failure(s) ---")
        for r in failures:
            print(
                f"  * [{r['suite']}] {r['run_id']} ({','.join(r['resolved_models'])}) "
                f"| agent={r['agent_status']} | naive={r['naive_single_record_pass']} "
                f"| csv_caught={not r['csv_audit_pass']} | codes={r['sqlite_failure_codes']}"
            )
            for d in r["sqlite_failure_details"]:
                print(f"      - {d}")


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Score Benchmark B runs via SQLite & CSV diffs")
    parser.add_argument(
        "--tasks",
        nargs="+",
        default=[str(base_dir / "tasks.json"), str(base_dir / "tasks_messy.json")],
    )
    parser.add_argument(
        "--runs-dirs",
        nargs="+",
        default=[str(base_dir / "runs"), str(base_dir / "runs_messy")],
    )
    parser.add_argument("--output", default=str(base_dir / "results.jsonl"))
    args = parser.parse_args()

    tasks: dict[str, dict[str, Any]] = {}
    for tp in args.tasks:
        p = Path(tp)
        if p.exists():
            for t in json.loads(p.read_text(encoding="utf-8")):
                tasks[t["task_id"]] = t

    audit_mod = _try_load_audit_module(base_dir)
    results: list[dict[str, Any]] = []
    for rd in args.runs_dirs:
        runs_dir = Path(rd)
        if not runs_dir.exists():
            continue
        suite_name = "clean_single_record" if runs_dir.name == "runs" else "messy_front_desk"
        run_dirs = sorted(
            p for p in runs_dir.iterdir() if p.is_dir() and (p / "trace.json").exists()
        )
        for rdir in run_dirs:
            trace = json.loads((rdir / "trace.json").read_text(encoding="utf-8"))
            task = tasks[trace["task_id"]]
            results.append(score_run(rdir, task, suite_name, audit_mod=audit_mod))

    out_path = Path(args.output)
    with out_path.open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")

    by_suite: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_suite[r["suite"]].append(r)

    for sname, sres in by_suite.items():
        print_summary(f"Suite: {sname}", sres)
    if len(by_suite) > 1:
        print_summary("COMBINED Benchmark B (All Suites)", results)


if __name__ == "__main__":
    main()
