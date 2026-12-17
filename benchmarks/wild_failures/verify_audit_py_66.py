#!/usr/bin/env python3
"""Independently verify all 66 wild benchmark runs with standalone root audit.py.

Uses ZERO code from score_sqlite.py: reads raw before.csv and after.csv exports
directly through audit.py and compares verdicts against SQLite ground truth in
results.jsonl.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent.parent
sys.path.insert(0, str(ROOT))

import audit  # noqa: E402


def main() -> int:
    tasks1 = {t["task_id"]: t for t in json.loads((BASE / "tasks.json").read_text())}
    tasks2 = {t["task_id"]: t for t in json.loads((BASE / "tasks_messy.json").read_text())}
    results = [
        json.loads(line)
        for line in (BASE / "results.jsonl").read_text().splitlines()
        if line.strip()
    ]

    matched = 0
    mismatches = 0
    for r in results:
        tid = r["task_id"]
        if tid in tasks1:
            t = tasks1[tid]
            run_dir = BASE / "runs" / r["run_id"]
            if t["expected_op"] == "add":
                rec = dict(t["expected_record"])
                rec.pop("id", None)
                intent = {"action": "add", "scope": "full_table", "target": {"fields": rec}}
            else:
                intent = {
                    "action": "update",
                    "scope": "full_table",
                    "target": {"id": t["target_id"], "fields": dict(t["expected_changes"])},
                }
        else:
            t = tasks2[tid]
            run_dir = BASE / "runs_messy" / r["run_id"]
            ops = []
            for add_rec in t.get("expected_adds", []):
                rec = dict(add_rec)
                rec.pop("id", None)
                ops.append({"action": "add", "target": {"fields": rec}})
            for upd in t.get("expected_updates", []):
                af = {}
                if upd.get("notes_must_preserve") or upd.get("notes_must_add"):
                    af["notes"] = {
                        "must_preserve": upd.get("notes_must_preserve", []),
                        "must_add": upd.get("notes_must_add", []),
                    }
                ops.append(
                    {
                        "action": "update",
                        "target": {
                            "id": upd["target_id"],
                            "fields": dict(upd.get("exact_changes", {})),
                            "append_fields": af,
                        },
                    }
                )
            intent = {"action": "composite", "scope": "full_table", "operations": ops}

        res = audit.audit_tables(
            audit.load_csv_file(str(run_dir / "before.csv")),
            audit.load_csv_file(str(run_dir / "after.csv")),
            intent,
            {"server_managed_columns": ["updated_at"]},
        )
        gt = "PASS" if r["sqlite_pass"] else "FAIL"
        if res["verdict"] == gt:
            matched += 1
        else:
            mismatches += 1
            print(f"MISMATCH {r['run_id']}: audit.py={res['verdict']} sqlite_gt={gt}")

    print(f"Standalone audit.py vs SQLite GT across all runs: {matched}/{len(results)}")
    return 0 if mismatches == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
