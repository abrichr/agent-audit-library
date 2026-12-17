#!/usr/bin/env python3
"""Run all 6 bundled synthetic clinic cases through audit.py.

Zero external dependencies. Prints the 2x2 Observability Theorem table,
clinic-specific policy cases, and SHA-256 input verification receipts.
"""

from __future__ import annotations

import os
import sys

import audit

ROOT = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(ROOT, "examples")
POLICY_CLINIC = os.path.join(EXAMPLES, "policy_clinic_default.json")
POLICY_STRICT = os.path.join(EXAMPLES, "policy_strict_unique_phone.json")


def run_case(case_dir: str, policy_path: str) -> dict:
    base = os.path.join(EXAMPLES, case_dir)
    return audit.audit_files(
        before_path=os.path.join(base, "before.csv"),
        after_path=os.path.join(base, "after.csv"),
        intent_path=os.path.join(base, "intent.json"),
        policy_path=policy_path,
    )


def key_reason(res: dict) -> str:
    if res["violations"]:
        v = res["violations"][0]
        if v["code"] == "bystander_modified":
            return f"bystander {v['id']} {v['field']}: {v['before']} -> {v['after']}"
        if v["code"] in {"unexpected_added_row", "duplicate_record"}:
            dup_codes = [x["code"] for x in res["violations"]]
            return ", ".join(dict.fromkeys(dup_codes))
        if v["code"] == "duplicate_phone":
            return f"shared phone {v['phone']} disallowed ({', '.join(v['ids'])})"
        return v["code"]
    if res["evidence_missing"]:
        return f"partial export ({res['scope']}); bystanders unobserved"
    if res["policy_notes"]:
        return "shared family phone allowed (distinct name/DOB)"
    return "all 5 bystanders identical; 1 clean insert"


def main() -> int:
    observability_specs = [
        ("case1_full_clean", "full_table", "clean insert", "PASS", POLICY_CLINIC),
        ("case2_full_bystander_edit", "full_table", "bystander edited", "FAIL", POLICY_CLINIC),
        ("case3_partial_clean", "new_record_only", "clean insert", "UNKNOWN", POLICY_CLINIC),
        ("case4_partial_bystander_edit", "new_record_only", "bystander edited", "UNKNOWN", POLICY_CLINIC),
    ]

    clinic_specs = [
        ("case5_duplicate_on_retry", "clinic_default", "retry dup (2 rows)", "FAIL", POLICY_CLINIC),
        ("case6_shared_family_phone", "clinic_default", "parent+child phone", "PASS", POLICY_CLINIC),
        ("case6_shared_family_phone", "strict_unique_phone", "parent+child phone", "FAIL", POLICY_STRICT),
    ]

    all_results: list[tuple[str, str, str, dict]] = []
    mismatches: list[str] = []

    print(f"agent-audit-library v{audit.VERSION} — Deterministic Audit Demo")
    print("=" * 94)
    print()
    print("1. 2x2 OBSERVABILITY THEOREM (Full Export vs. Partial Export x Clean vs. Silent Edit)")
    print("-" * 94)
    print(f"{'Case':<30} {'Scope':<16} {'True DB State':<18} {'Verdict':<8} {'Exit':<5} {'Reason'}")
    print("-" * 94)

    obs_by_case: dict[str, dict] = {}
    for case_name, scope_lbl, truth_lbl, expected, pol in observability_specs:
        res = run_case(case_name, pol)
        obs_by_case[case_name] = res
        all_results.append((case_name, res["policy"]["name"], expected, res))
        if res["verdict"] != expected:
            mismatches.append(f"{case_name}: expected {expected}, got {res['verdict']}")
        print(
            f"{case_name:<30} {scope_lbl:<16} {truth_lbl:<18} "
            f"{res['verdict']:<8} {res['exit_code']:<5} {key_reason(res)}"
        )

    c3 = obs_by_case["case3_partial_clean"]
    c4 = obs_by_case["case4_partial_bystander_edit"]
    same_before = c3["sha256"]["before"] == c4["sha256"]["before"]
    same_after = c3["sha256"]["after"] == c4["sha256"]["after"]
    print()
    print("   Indistinguishability proof (Case 3 vs. Case 4):")
    print(f"     before.csv SHA-256 identical: {same_before} ({c3['sha256']['before'][:16]}...)")
    print(f"     after.csv  SHA-256 identical: {same_after} ({c3['sha256']['after'][:16]}...)")
    print("     Any verifier returning PASS on Case 3 must emit a false PASS on Case 4.")
    print()

    print("2. CLINIC-SPECIFIC POLICY CASES (Retry Duplicates & Shared Family Phone)")
    print("-" * 94)
    print(f"{'Case':<30} {'Policy':<20} {'Scenario':<19} {'Verdict':<8} {'Exit':<5} {'Reason'}")
    print("-" * 94)

    for case_name, pol_lbl, scen_lbl, expected, pol in clinic_specs:
        res = run_case(case_name, pol)
        all_results.append((case_name, pol_lbl, expected, res))
        if res["verdict"] != expected:
            mismatches.append(f"{case_name} ({pol_lbl}): expected {expected}, got {res['verdict']}")
        print(
            f"{case_name:<30} {pol_lbl:<20} {scen_lbl:<19} "
            f"{res['verdict']:<8} {res['exit_code']:<5} {key_reason(res)}"
        )

    print()
    print("3. SHA-256 INPUT RECEIPTS")
    print("-" * 94)
    print(f"{'Case':<30} {'Policy':<20} {'before.csv (sha256[:16])':<26} {'after.csv (sha256[:16])'}")
    print("-" * 94)
    for case_name, pol_lbl, _, res in all_results:
        bsha = (res["sha256"]["before"] or "")[:16]
        asha = (res["sha256"]["after"] or "")[:16]
        print(f"{case_name:<30} {pol_lbl:<20} {bsha:<26} {asha}")

    print("-" * 94)
    if mismatches:
        print(f"DEMO FAILED: {len(mismatches)} mismatch(es): {mismatches}")
        return 1
    print(f"OK: {len(all_results)}/{len(all_results)} runs matched expected verdicts (0 false PASSes).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
