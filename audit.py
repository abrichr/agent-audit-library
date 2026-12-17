#!/usr/bin/env python3
"""Deterministic post-action state auditor for agent-driven table mutations.

Pure Python 3 standard library only (zero external dependencies).
Verdict taxonomy (three-valued Kleene logic):
  - PASS    (exit 0): All required invariants proven true under complete evidence.
  - FAIL    (exit 1): At least one invariant proven violated.
  - UNKNOWN (exit 2): No violation proven, but evidence is incomplete/unobservable.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
from typing import Any

VERSION = "0.1.0"

EXIT_CODES = {
    "PASS": 0,
    "FAIL": 1,
    "UNKNOWN": 2,
}

DEFAULT_POLICY: dict[str, Any] = {
    "name": "clinic_default",
    "primary_key": "id",
    "required_columns": [],
    "require_full_table_scope": True,
    "require_non_empty_baseline": True,
    "allow_shared_phone_with_distinct_name_or_dob": True,
    "phone_field": "phone",
    "name_field": "full_name",
    "dob_field": "dob",
    "strict_column_set": True,
    "server_managed_columns": [],
}

VALID_ACTIONS = {"add", "update", "delete", "composite"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def norm_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def norm_phone(value: str) -> str:
    digits = re.sub(r"\D+", "", value)
    return digits if digits else norm_text(value)


def parse_csv_bytes(data: bytes, path: str | None = None) -> dict[str, Any]:
    """Parse raw CSV bytes without silently masking duplicate headers or ragged rows."""
    info: dict[str, Any] = {
        "path": path,
        "exists": True,
        "sha256": sha256_bytes(data),
        "columns": [],
        "rows": [],
        "row_count": 0,
        "empty_file": False,
        "duplicate_columns": [],
        "blank_columns": [],
        "ragged_rows": [],
        "parse_error": None,
    }
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        info["parse_error"] = f"UTF-8 decode error: {exc}"
        return info

    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        raw_rows = list(reader)
    except csv.Error as exc:
        info["parse_error"] = f"CSV parse error: {exc}"
        return info

    if not raw_rows:
        info["empty_file"] = True
        return info

    header = raw_rows[0]
    info["columns"] = list(header)

    seen_cols: set[str] = set()
    dup_cols: list[str] = []
    for col in header:
        if col == "":
            info["blank_columns"].append(col)
        if col in seen_cols and col not in dup_cols:
            dup_cols.append(col)
        seen_cols.add(col)
    info["duplicate_columns"] = dup_cols

    rows: list[dict[str, str]] = []
    for idx, vals in enumerate(raw_rows[1:], start=2):
        if len(vals) != len(header):
            info["ragged_rows"].append(
                {"line": idx, "expected_columns": len(header), "actual_columns": len(vals)}
            )
            continue
        rows.append(dict(zip(header, vals)))

    info["rows"] = rows
    info["row_count"] = len(rows)
    return info


def load_csv_file(path: str | None) -> dict[str, Any]:
    if not path:
        return {
            "path": None,
            "exists": False,
            "sha256": None,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "empty_file": True,
            "duplicate_columns": [],
            "blank_columns": [],
            "ragged_rows": [],
            "parse_error": "File path not provided.",
        }
    if not os.path.isfile(path):
        return {
            "path": path,
            "exists": False,
            "sha256": None,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "empty_file": True,
            "duplicate_columns": [],
            "blank_columns": [],
            "ragged_rows": [],
            "parse_error": f"File not found: {path}",
        }
    with open(path, "rb") as fh:
        return parse_csv_bytes(fh.read(), path=path)


def load_json_file(path: str | None) -> tuple[dict[str, Any] | None, str | None, str | None]:
    if not path:
        return None, None, None
    if not os.path.isfile(path):
        return None, None, f"File not found: {path}"
    with open(path, "rb") as fh:
        raw = fh.read()
    digest = sha256_bytes(raw)
    try:
        parsed = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, digest, f"JSON parse error in {path}: {exc}"
    if not isinstance(parsed, dict):
        return None, digest, f"Expected JSON object in {path}."
    return parsed, digest, None


def merge_policy(policy_override: dict[str, Any] | None) -> dict[str, Any]:
    policy = dict(DEFAULT_POLICY)
    if policy_override:
        policy.update(policy_override)
    return policy


def _index_rows_by_pk(
    rows: list[dict[str, str]], pk: str
) -> tuple[dict[str, dict[str, str]], list[str], list[int], list[str]]:
    """Return (by_id, ordered_ids, blank_key_row_lines, duplicate_ids)."""
    by_id: dict[str, dict[str, str]] = {}
    ordered_ids: list[str] = []
    blank_lines: list[int] = []
    dup_ids: list[str] = []

    for idx, row in enumerate(rows, start=2):
        key = row.get(pk, "")
        if key == "" or key.strip() == "":
            blank_lines.append(idx)
            continue
        if key in by_id:
            if key not in dup_ids:
                dup_ids.append(key)
        else:
            by_id[key] = row
            ordered_ids.append(key)
    return by_id, ordered_ids, blank_lines, dup_ids


def audit_tables(
    before_info: dict[str, Any],
    after_info: dict[str, Any],
    intent: dict[str, Any] | None,
    policy_override: dict[str, Any] | None = None,
    *,
    intent_path: str | None = None,
    intent_sha256: str | None = None,
    intent_error: str | None = None,
    policy_path: str | None = None,
    policy_sha256: str | None = None,
    policy_error: str | None = None,
    scope_override: str | None = None,
) -> dict[str, Any]:
    """Run all observability, intended-change, duplicate, and bystander invariants."""
    policy = merge_policy(policy_override)
    server_managed_cols: set[str] = {str(c) for c in policy.get("server_managed_columns", [])}
    evidence_checked: list[dict[str, Any]] = []
    evidence_missing: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    bystander_diffs: list[dict[str, Any]] = []
    policy_notes: list[str] = []

    # --- 1. Validate policy & intent inputs ---
    if policy_error:
        evidence_missing.append(
            {
                "check": "policy_file",
                "reason": policy_error,
                "unknowable": "Policy rules could not be loaded.",
            }
        )

    action: str | None = None
    scope: str | None = scope_override
    pk: str = str(policy.get("primary_key") or "id")
    target: dict[str, Any] = {}
    target_id: str | None = None
    target_fields: dict[str, str] = {}
    composite_ops: list[dict[str, Any]] = []
    all_intent_field_names: list[str] = []
    intent_valid = False

    if intent_error or not isinstance(intent, dict):
        evidence_missing.append(
            {
                "check": "intent_spec",
                "reason": intent_error or "Intent specification is missing or not a JSON object.",
                "unknowable": "Intended state transition cannot be verified.",
            }
        )
    else:
        raw_action = intent.get("action")
        if raw_action not in VALID_ACTIONS:
            evidence_missing.append(
                {
                    "check": "intent_spec",
                    "reason": f"Invalid or missing action {raw_action!r} (expected one of {sorted(VALID_ACTIONS)}).",
                    "unknowable": "Intended state transition cannot be verified.",
                }
            )
        else:
            action = str(raw_action)
            if scope is None:
                raw_scope = intent.get("scope", intent.get("export_scope"))
                scope = str(raw_scope) if raw_scope is not None else None
            if intent.get("primary_key"):
                pk = str(intent["primary_key"])
            if action == "composite":
                raw_ops = intent.get("operations")
                if not isinstance(raw_ops, list) or not raw_ops:
                    evidence_missing.append(
                        {
                            "check": "intent_spec",
                            "reason": "Composite intent requires a non-empty 'operations' list.",
                            "unknowable": "Intended multi-record transitions cannot be verified.",
                        }
                    )
                else:
                    ops_ok = True
                    for idx_op, raw_op in enumerate(raw_ops):
                        if not isinstance(raw_op, dict) or raw_op.get("action") not in {"add", "update", "delete"}:
                            ops_ok = False
                            evidence_missing.append(
                                {
                                    "check": "intent_spec",
                                    "reason": f"Composite operation #{idx_op} has invalid action.",
                                    "unknowable": "Intended multi-record transitions cannot be verified.",
                                }
                            )
                            break
                        op_action = str(raw_op["action"])
                        op_target = raw_op.get("target")
                        if not isinstance(op_target, dict):
                            ops_ok = False
                            evidence_missing.append(
                                {
                                    "check": "intent_spec",
                                    "reason": f"Composite operation #{idx_op} missing 'target' object.",
                                    "unknowable": "Intended multi-record transitions cannot be verified.",
                                }
                            )
                            break
                        raw_tid = op_target.get("id")
                        op_tid = str(raw_tid) if raw_tid is not None and str(raw_tid) != "" else None
                        raw_f = op_target.get("fields", {})
                        raw_af = op_target.get("append_fields", {})
                        if not isinstance(raw_f, dict) or not isinstance(raw_af, dict):
                            ops_ok = False
                            evidence_missing.append(
                                {
                                    "check": "intent_spec",
                                    "reason": f"Composite operation #{idx_op} has invalid 'fields' or 'append_fields'.",
                                    "unknowable": "Intended multi-record transitions cannot be verified.",
                                }
                            )
                            break
                        if op_action in {"update", "delete"} and op_tid is None:
                            ops_ok = False
                            evidence_missing.append(
                                {
                                    "check": "intent_spec",
                                    "reason": f"Composite operation #{idx_op} ({op_action}) requires 'target.id'.",
                                    "unknowable": "Target record identity cannot be verified.",
                                }
                            )
                            break
                        op_fields = {str(k): str(v) for k, v in raw_f.items()}
                        op_append: dict[str, dict[str, list[str]]] = {}
                        for af_col, af_spec in raw_af.items():
                            if isinstance(af_spec, dict):
                                op_append[str(af_col)] = {
                                    "must_preserve": [str(x) for x in af_spec.get("must_preserve", [])],
                                    "must_add": [str(x) for x in af_spec.get("must_add", [])],
                                }
                        all_intent_field_names.extend(op_fields.keys())
                        all_intent_field_names.extend(op_append.keys())
                        composite_ops.append(
                            {
                                "action": op_action,
                                "id": op_tid,
                                "fields": op_fields,
                                "append_fields": op_append,
                            }
                        )
                    if ops_ok:
                        intent_valid = True
            else:
                raw_target = intent.get("target")
                if not isinstance(raw_target, dict):
                    evidence_missing.append(
                        {
                            "check": "intent_spec",
                            "reason": "Intent is missing 'target' object.",
                            "unknowable": "Target record and expected fields cannot be verified.",
                        }
                    )
                else:
                    target = raw_target
                    raw_tid = target.get("id")
                    target_id = str(raw_tid) if raw_tid is not None and str(raw_tid) != "" else None
                    raw_fields = target.get("fields", {})
                    if not isinstance(raw_fields, dict):
                        evidence_missing.append(
                            {
                                "check": "intent_spec",
                                "reason": "Intent 'target.fields' must be a JSON object.",
                                "unknowable": "Expected target field values cannot be verified.",
                            }
                        )
                    else:
                        target_fields = {str(k): str(v) for k, v in raw_fields.items()}
                        all_intent_field_names.extend(target_fields.keys())
                        if action in {"update", "delete"} and target_id is None:
                            evidence_missing.append(
                                {
                                    "check": "intent_spec",
                                    "reason": f"Action {action!r} requires a non-empty 'target.id'.",
                                    "unknowable": "Target record identity cannot be verified.",
                                }
                            )
                        else:
                            intent_valid = True

    # --- 2. Observability & Evidence Completeness Check FIRST ---
    full_scope = scope == "full_table"
    active_only_scope = scope == "active_records_only"
    require_full_scope = bool(policy.get("require_full_table_scope", True))

    if require_full_scope and not full_scope:
        if active_only_scope:
            unknowable_msg = (
                "Active-records-only exports do not include archived/inactive patients "
                "or sub-record chart deletions (notes, appointments, billing entries); "
                "changes to inactive records or sub-records remain unobservable."
            )
            checked_detail = (
                "Export scope is 'active_records_only'; active bystanders are checked for "
                "edits or disappearance, but inactive/archived records and chart sub-records are unobservable."
            )
        else:
            unknowable_msg = (
                "Collateral preservation of unexported bystander records and "
                "table-wide duplicate absence cannot be verified."
            )
            checked_detail = (
                f"Partial or unverified export scope ({scope!r}); full-table invariants are unobservable."
            )
        evidence_missing.append(
            {
                "check": "observability_scope",
                "reason": f"Export scope is {scope!r} (requires 'full_table').",
                "unknowable": unknowable_msg,
            }
        )
        evidence_checked.append(
            {
                "check": "observability_scope",
                "status": "unknown",
                "detail": checked_detail,
            }
        )
    else:
        evidence_checked.append(
            {
                "check": "observability_scope",
                "status": "pass",
                "detail": f"Export scope is {scope!r}.",
            }
        )

    # Check before.csv structural availability
    before_usable = True
    if not before_info["exists"] or before_info["parse_error"]:
        before_usable = False
        evidence_missing.append(
            {
                "check": "baseline_snapshot",
                "reason": before_info["parse_error"] or "before.csv is missing.",
                "unknowable": "Pre-action baseline records cannot be verified for collateral preservation.",
            }
        )
    elif before_info["empty_file"] or not before_info["columns"]:
        before_usable = False
        evidence_missing.append(
            {
                "check": "baseline_snapshot",
                "reason": "before.csv is empty (no header row).",
                "unknowable": "Pre-action baseline schema and records are missing.",
            }
        )
    else:
        if before_info["duplicate_columns"]:
            before_usable = False
            evidence_missing.append(
                {
                    "check": "baseline_schema",
                    "reason": f"before.csv has duplicate column header(s): {before_info['duplicate_columns']}.",
                    "unknowable": "Ambiguous column mapping prevents reliable baseline comparison.",
                }
            )
        if before_info["blank_columns"]:
            before_usable = False
            evidence_missing.append(
                {
                    "check": "baseline_schema",
                    "reason": "before.csv has empty column header name(s).",
                    "unknowable": "Ambiguous column mapping prevents reliable baseline comparison.",
                }
            )
        if before_info["ragged_rows"]:
            before_usable = False
            evidence_missing.append(
                {
                    "check": "baseline_integrity",
                    "reason": f"before.csv has {len(before_info['ragged_rows'])} malformed/ragged row(s).",
                    "unknowable": "Baseline rows have mismatched column counts and cannot be trusted.",
                }
            )
        if pk not in before_info["columns"]:
            before_usable = False
            evidence_missing.append(
                {
                    "check": "baseline_primary_key",
                    "reason": f"Primary key column {pk!r} is missing from before.csv.",
                    "unknowable": "Rows cannot be matched across before/after snapshots without a stable primary key.",
                }
            )

    # Check after.csv structural availability
    after_usable = True
    if not after_info["exists"] or after_info["parse_error"]:
        after_usable = False
        evidence_missing.append(
            {
                "check": "after_snapshot",
                "reason": after_info["parse_error"] or "after.csv is missing.",
                "unknowable": "Post-action state cannot be inspected.",
            }
        )
    elif after_info["empty_file"] or not after_info["columns"]:
        after_usable = False
        evidence_missing.append(
            {
                "check": "after_snapshot",
                "reason": "after.csv is empty (no header row).",
                "unknowable": "Post-action table schema and rows are missing.",
            }
        )
    else:
        if after_info["duplicate_columns"]:
            after_usable = False
            evidence_missing.append(
                {
                    "check": "after_schema",
                    "reason": f"after.csv has duplicate column header(s): {after_info['duplicate_columns']}.",
                    "unknowable": "Ambiguous column mapping prevents reliable post-action inspection.",
                }
            )
        if after_info["blank_columns"]:
            after_usable = False
            evidence_missing.append(
                {
                    "check": "after_schema",
                    "reason": "after.csv has empty column header name(s).",
                    "unknowable": "Ambiguous column mapping prevents reliable post-action inspection.",
                }
            )
        if after_info["ragged_rows"]:
            violations.append(
                {
                    "code": "malformed_after_row",
                    "message": (
                        f"after.csv contains {len(after_info['ragged_rows'])} ragged row(s) "
                        f"with mismatched column counts (lines {[r['line'] for r in after_info['ragged_rows']]})."
                    ),
                    "details": after_info["ragged_rows"],
                }
            )
        if pk not in after_info["columns"]:
            after_usable = False
            evidence_missing.append(
                {
                    "check": "after_primary_key",
                    "reason": f"Primary key column {pk!r} is missing from after.csv.",
                    "unknowable": "Rows cannot be aligned across snapshots or checked for bystander corruption without a primary key.",
                }
            )

    # Check required columns (from policy + intent target fields)
    policy_req_cols = [str(c) for c in policy.get("required_columns", [])]
    all_req_after_cols = list(dict.fromkeys([pk, *policy_req_cols, *all_intent_field_names]))
    if after_usable:
        missing_after_cols = [c for c in all_req_after_cols if c not in after_info["columns"]]
        if missing_after_cols:
            evidence_missing.append(
                {
                    "check": "required_columns_after",
                    "reason": f"Required column(s) {missing_after_cols} missing from after.csv.",
                    "unknowable": f"Fields {missing_after_cols} cannot be verified in post-action export.",
                }
            )
    if before_usable and policy_req_cols:
        missing_before_cols = [c for c in policy_req_cols if c not in before_info["columns"]]
        if missing_before_cols:
            evidence_missing.append(
                {
                    "check": "required_columns_before",
                    "reason": f"Required column(s) {missing_before_cols} missing from before.csv.",
                    "unknowable": f"Baseline values for {missing_before_cols} cannot be verified.",
                }
            )

    # Check schema alignment between before and after
    strict_cols = bool(policy.get("strict_column_set", True))
    if before_usable and after_usable:
        dropped_cols = [c for c in before_info["columns"] if c not in after_info["columns"]]
        extra_cols = [c for c in after_info["columns"] if c not in before_info["columns"]]
        if dropped_cols:
            if full_scope and strict_cols:
                violations.append(
                    {
                        "code": "schema_column_dropped",
                        "columns": dropped_cols,
                        "message": f"Column(s) {dropped_cols} present in before.csv were dropped in after.csv.",
                    }
                )
            else:
                evidence_missing.append(
                    {
                        "check": "schema_columns",
                        "reason": f"Column(s) {dropped_cols} present in before.csv are absent from after.csv.",
                        "unknowable": f"Bystander preservation in dropped column(s) {dropped_cols} cannot be verified.",
                    }
                )
        if extra_cols and full_scope and strict_cols:
            violations.append(
                {
                    "code": "schema_column_added",
                    "columns": extra_cols,
                    "message": f"Unexpected column(s) {extra_cols} appeared in after.csv.",
                }
            )

    # Check baseline non-emptiness when required
    require_non_empty = bool(policy.get("require_non_empty_baseline", True))
    if before_usable and require_non_empty and before_info["row_count"] == 0:
        evidence_missing.append(
            {
                "check": "baseline_rows",
                "reason": "before.csv contains 0 data rows (empty baseline).",
                "unknowable": "Collateral preservation of pre-existing records cannot be verified without baseline rows.",
            }
        )

    # Index primary keys and verify key uniqueness / non-blankness
    before_by_id: dict[str, dict[str, str]] = {}
    before_order: list[str] = []
    if before_usable:
        before_by_id, before_order, before_blank, before_dups = _index_rows_by_pk(
            before_info["rows"], pk
        )
        if before_blank:
            before_usable = False
            evidence_missing.append(
                {
                    "check": "baseline_primary_key",
                    "reason": f"before.csv has blank {pk!r} value(s) on line(s) {before_blank}.",
                    "unknowable": "Baseline rows without primary keys cannot be aligned reliably.",
                }
            )
        if before_dups:
            before_usable = False
            evidence_missing.append(
                {
                    "check": "baseline_primary_key",
                    "reason": f"before.csv has duplicate {pk!r} value(s): {before_dups}.",
                    "unknowable": "Non-unique baseline primary keys make row identity ambiguous.",
                }
            )

    after_by_id: dict[str, dict[str, str]] = {}
    after_order: list[str] = []
    if after_usable:
        after_by_id, after_order, after_blank, after_dups = _index_rows_by_pk(
            after_info["rows"], pk
        )
        if after_blank:
            if len(after_blank) == len(after_info["rows"]) and len(after_info["rows"]) > 0:
                after_usable = False
                evidence_missing.append(
                    {
                        "check": "after_primary_key",
                        "reason": f"All rows in after.csv have blank {pk!r} values.",
                        "unknowable": "Post-action rows lack primary keys and cannot be aligned.",
                    }
                )
            else:
                violations.append(
                    {
                        "code": "blank_primary_key_in_after",
                        "lines": after_blank,
                        "message": f"after.csv contains row(s) with blank {pk!r} on line(s) {after_blank}.",
                    }
                )
        if after_dups:
            violations.append(
                {
                    "code": "duplicate_primary_key_in_after",
                    "ids": after_dups,
                    "message": f"after.csv contains duplicate primary key(s) {after_dups}.",
                }
            )

    if before_usable and after_usable:
        evidence_checked.append(
            {
                "check": "primary_key_integrity",
                "status": "fail" if any(
                    v["code"] in {"blank_primary_key_in_after", "duplicate_primary_key_in_after"}
                    for v in violations
                ) else "pass",
                "detail": (
                    f"Primary key {pk!r} present in both snapshots "
                    f"({len(before_order)} baseline row(s), {len(after_info['rows'])} post-action row(s))."
                ),
            }
        )
    else:
        evidence_checked.append(
            {
                "check": "primary_key_integrity",
                "status": "unknown",
                "detail": f"Primary key {pk!r} integrity could not be established across both snapshots.",
            }
        )

    # --- 3. Intended Change Check ---
    intended_violations_before = len(violations)
    if intent_valid and after_usable:
        if action == "add":
            if full_scope and before_usable:
                if target_id is not None and target_id in before_by_id:
                    violations.append(
                        {
                            "code": "target_id_already_exists",
                            "id": target_id,
                            "message": f"Intended add target {target_id!r} already existed in before.csv.",
                        }
                    )
                added_rows = [r for r in after_info["rows"] if r.get(pk, "") not in before_by_id]
                if not added_rows:
                    violations.append(
                        {
                            "code": "intended_add_missing",
                            "id": target_id,
                            "message": "Intended new record was not added to after.csv.",
                        }
                    )
                else:
                    matched_row: dict[str, str] | None = None
                    if target_id is not None:
                        id_matches = [r for r in added_rows if r.get(pk) == target_id]
                        if not id_matches:
                            violations.append(
                                {
                                    "code": "intended_add_missing",
                                    "id": target_id,
                                    "message": f"Intended new record with {pk}={target_id!r} not found in after.csv.",
                                }
                            )
                        else:
                            matched_row = id_matches[0]
                            for field, expected_val in target_fields.items():
                                if field not in after_info["columns"]:
                                    continue
                                actual_val = matched_row.get(field)
                                if actual_val != expected_val:
                                    violations.append(
                                        {
                                            "code": "intended_field_mismatch",
                                            "id": target_id,
                                            "field": field,
                                            "expected": expected_val,
                                            "actual": actual_val,
                                            "message": (
                                                f"Intended record {target_id!r} field {field!r} "
                                                f"expected {expected_val!r}, got {actual_val!r}."
                                            ),
                                        }
                                    )
                        extra_added = [r for r in added_rows if r is not matched_row]
                        for extra in extra_added:
                            violations.append(
                                {
                                    "code": "unexpected_added_row",
                                    "id": extra.get(pk, ""),
                                    "message": (
                                        f"Unexpected additional row {extra.get(pk, '')!r} was added "
                                        f"alongside the single intended insertion."
                                    ),
                                }
                            )
                    else:
                        # No target_id specified: find an added row matching all target_fields
                        exact_matches = [
                            r
                            for r in added_rows
                            if all(
                                r.get(f) == v
                                for f, v in target_fields.items()
                                if f in after_info["columns"]
                            )
                        ]
                        if exact_matches:
                            matched_row = exact_matches[0]
                            for extra in added_rows:
                                if extra is not matched_row:
                                    violations.append(
                                        {
                                            "code": "unexpected_added_row",
                                            "id": extra.get(pk, ""),
                                            "message": (
                                                f"Unexpected additional row {extra.get(pk, '')!r} was added "
                                                f"(expected exactly 1 added row)."
                                            ),
                                        }
                                    )
                        else:
                            # Compare against the first added row to give actionable mismatch diagnostics
                            candidate = added_rows[0]
                            for field, expected_val in target_fields.items():
                                if field not in after_info["columns"]:
                                    continue
                                actual_val = candidate.get(field)
                                if actual_val != expected_val:
                                    violations.append(
                                        {
                                            "code": "intended_field_mismatch",
                                            "id": candidate.get(pk, ""),
                                            "field": field,
                                            "expected": expected_val,
                                            "actual": actual_val,
                                            "message": (
                                                f"Added row {candidate.get(pk, '')!r} field {field!r} "
                                                f"expected {expected_val!r}, got {actual_val!r}."
                                            ),
                                        }
                                    )
                            for extra in added_rows[1:]:
                                violations.append(
                                    {
                                        "code": "unexpected_added_row",
                                        "id": extra.get(pk, ""),
                                        "message": f"Unexpected additional row {extra.get(pk, '')!r} was added.",
                                    }
                                )
            else:
                # Partial export or missing baseline: inspect visible rows in after.csv
                if target_id is not None:
                    id_matches = [r for r in after_info["rows"] if r.get(pk) == target_id]
                    if not id_matches:
                        violations.append(
                            {
                                "code": "intended_add_missing",
                                "id": target_id,
                                "message": f"Intended new record {target_id!r} not found in after.csv.",
                            }
                        )
                    else:
                        matched_row = id_matches[0]
                        for field, expected_val in target_fields.items():
                            if field not in after_info["columns"]:
                                continue
                            actual_val = matched_row.get(field)
                            if actual_val != expected_val:
                                violations.append(
                                    {
                                        "code": "intended_field_mismatch",
                                        "id": target_id,
                                        "field": field,
                                        "expected": expected_val,
                                        "actual": actual_val,
                                        "message": (
                                            f"Intended record {target_id!r} field {field!r} "
                                            f"expected {expected_val!r}, got {actual_val!r}."
                                        ),
                                    }
                                )
                else:
                    exact_matches = [
                        r
                        for r in after_info["rows"]
                        if all(
                            r.get(f) == v
                            for f, v in target_fields.items()
                            if f in after_info["columns"]
                        )
                    ]
                    if not exact_matches:
                        violations.append(
                            {
                                "code": "intended_add_missing",
                                "id": None,
                                "message": "No row matching intended target fields was found in after.csv.",
                            }
                        )

        elif action == "update":
            assert target_id is not None
            if before_usable and target_id not in before_by_id:
                violations.append(
                    {
                        "code": "update_target_not_in_baseline",
                        "id": target_id,
                        "message": f"Update target {target_id!r} did not exist in before.csv.",
                    }
                )
            if target_id not in after_by_id:
                violations.append(
                    {
                        "code": "intended_update_missing",
                        "id": target_id,
                        "message": f"Update target {target_id!r} is missing from after.csv.",
                    }
                )
            else:
                after_row = after_by_id[target_id]
                for field, expected_val in target_fields.items():
                    if field not in after_info["columns"]:
                        continue
                    actual_val = after_row.get(field)
                    if actual_val != expected_val:
                        violations.append(
                            {
                                "code": "intended_field_mismatch",
                                "id": target_id,
                                "field": field,
                                "expected": expected_val,
                                "actual": actual_val,
                                "message": (
                                    f"Updated record {target_id!r} field {field!r} "
                                    f"expected {expected_val!r}, got {actual_val!r}."
                                ),
                            }
                        )
                if before_usable and target_id in before_by_id:
                    before_row = before_by_id[target_id]
                    for col in before_info["columns"]:
                        if (
                            col in target_fields
                            or col in server_managed_cols
                            or col not in after_info["columns"]
                        ):
                            continue
                        if before_row.get(col) != after_row.get(col):
                            bystander_diffs.append(
                                {
                                    "id": target_id,
                                    "status": "unintended_field_edit",
                                    "field": col,
                                    "before": before_row.get(col),
                                    "after": after_row.get(col),
                                }
                            )
                            violations.append(
                                {
                                    "code": "unintended_target_field_modified",
                                    "id": target_id,
                                    "field": col,
                                    "before": before_row.get(col),
                                    "after": after_row.get(col),
                                    "message": (
                                        f"Target record {target_id!r} non-target field {col!r} "
                                        f"silently changed from {before_row.get(col)!r} to {after_row.get(col)!r}."
                                    ),
                                }
                            )
            if full_scope and before_usable:
                for extra in [r for r in after_info["rows"] if r.get(pk, "") not in before_by_id]:
                    violations.append(
                        {
                            "code": "unexpected_added_row",
                            "id": extra.get(pk, ""),
                            "message": f"Unexpected row {extra.get(pk, '')!r} was added during an 'update' action.",
                        }
                    )

        elif action == "delete":
            assert target_id is not None
            if before_usable:
                if target_id not in before_by_id:
                    violations.append(
                        {
                            "code": "delete_target_not_in_baseline",
                            "id": target_id,
                            "message": f"Delete target {target_id!r} did not exist in before.csv.",
                        }
                    )
                else:
                    before_row = before_by_id[target_id]
                    for field, expected_val in target_fields.items():
                        if field in before_info["columns"] and before_row.get(field) != expected_val:
                            violations.append(
                                {
                                    "code": "delete_target_field_mismatch",
                                    "id": target_id,
                                    "field": field,
                                    "expected": expected_val,
                                    "actual": before_row.get(field),
                                    "message": (
                                        f"Baseline record {target_id!r} field {field!r} "
                                        f"expected {expected_val!r}, got {before_row.get(field)!r}."
                                    ),
                                }
                            )
            if target_id in after_by_id:
                violations.append(
                    {
                        "code": "intended_delete_still_present",
                        "id": target_id,
                        "message": f"Delete target {target_id!r} is still present in after.csv.",
                    }
                )
            if full_scope and before_usable:
                for extra in [r for r in after_info["rows"] if r.get(pk, "") not in before_by_id]:
                    violations.append(
                        {
                            "code": "unexpected_added_row",
                            "id": extra.get(pk, ""),
                            "message": f"Unexpected row {extra.get(pk, '')!r} was added during a 'delete' action.",
                        }
                    )

        elif action == "composite":
            add_ops = [op for op in composite_ops if op["action"] == "add"]
            update_ops = [op for op in composite_ops if op["action"] == "update"]
            delete_ops = [op for op in composite_ops if op["action"] == "delete"]

            # 1) Verify all add operations 1-to-1 against newly added rows
            candidate_added = (
                [r for r in after_info["rows"] if r.get(pk, "") not in before_by_id]
                if (full_scope and before_usable)
                else list(after_info["rows"])
            )
            used_added_indices: set[int] = set()
            for op in add_ops:
                op_tid = op["id"]
                op_fields = op["fields"]
                if op_tid is not None and full_scope and before_usable and op_tid in before_by_id:
                    violations.append(
                        {
                            "code": "target_id_already_exists",
                            "id": op_tid,
                            "message": f"Intended add target {op_tid!r} already existed in before.csv.",
                        }
                    )
                matched_idx: int | None = None
                for idx_r, row in enumerate(candidate_added):
                    if idx_r in used_added_indices:
                        continue
                    if op_tid is not None and row.get(pk) != op_tid:
                        continue
                    if all(
                        row.get(f) == v
                        for f, v in op_fields.items()
                        if f in after_info["columns"]
                    ):
                        matched_idx = idx_r
                        break
                if matched_idx is not None:
                    used_added_indices.add(matched_idx)
                else:
                    violations.append(
                        {
                            "code": "intended_add_missing",
                            "id": op_tid,
                            "message": f"Intended composite add ({op_fields}) not found in after.csv.",
                        }
                    )
            if full_scope and before_usable:
                for idx_r, extra in enumerate(candidate_added):
                    if idx_r not in used_added_indices:
                        violations.append(
                            {
                                "code": "unexpected_added_row",
                                "id": extra.get(pk, ""),
                                "message": f"Unexpected row {extra.get(pk, '')!r} was added during composite task.",
                            }
                        )

            # 2) Verify all update operations (exact fields + non-destructive append fields)
            for op in update_ops:
                op_tid = op["id"]
                assert op_tid is not None
                op_fields = op["fields"]
                op_append = op["append_fields"]
                if before_usable and op_tid not in before_by_id:
                    violations.append(
                        {
                            "code": "update_target_not_in_baseline",
                            "id": op_tid,
                            "message": f"Update target {op_tid!r} did not exist in before.csv.",
                        }
                    )
                if op_tid not in after_by_id:
                    violations.append(
                        {
                            "code": "intended_update_missing",
                            "id": op_tid,
                            "message": f"Update target {op_tid!r} is missing from after.csv.",
                        }
                    )
                    continue
                after_row = after_by_id[op_tid]
                for field, expected_val in op_fields.items():
                    if field not in after_info["columns"]:
                        continue
                    actual_val = after_row.get(field)
                    if actual_val != expected_val:
                        violations.append(
                            {
                                "code": "intended_field_mismatch",
                                "id": op_tid,
                                "field": field,
                                "expected": expected_val,
                                "actual": actual_val,
                                "message": (
                                    f"Updated record {op_tid!r} field {field!r} "
                                    f"expected {expected_val!r}, got {actual_val!r}."
                                ),
                            }
                        )
                for field, spec in op_append.items():
                    if field not in after_info["columns"]:
                        continue
                    actual_norm = norm_text(after_row.get(field, ""))
                    for phrase in spec.get("must_preserve", []):
                        if norm_text(phrase) not in actual_norm:
                            violations.append(
                                {
                                    "code": "append_erased_existing_content",
                                    "id": op_tid,
                                    "field": field,
                                    "expected": phrase,
                                    "actual": after_row.get(field, ""),
                                    "message": (
                                        f"Updated record {op_tid!r} field {field!r} erased required "
                                        f"existing content {phrase!r}."
                                    ),
                                }
                            )
                    for phrase in spec.get("must_add", []):
                        if norm_text(phrase) not in actual_norm:
                            violations.append(
                                {
                                    "code": "append_missing_new_content",
                                    "id": op_tid,
                                    "field": field,
                                    "expected": phrase,
                                    "actual": after_row.get(field, ""),
                                    "message": (
                                        f"Updated record {op_tid!r} field {field!r} is missing "
                                        f"appended content {phrase!r}."
                                    ),
                                }
                            )
                if before_usable and op_tid in before_by_id:
                    before_row = before_by_id[op_tid]
                    allowed_mod = set(op_fields.keys()) | set(op_append.keys()) | server_managed_cols
                    for col in before_info["columns"]:
                        if col in allowed_mod or col not in after_info["columns"]:
                            continue
                        if before_row.get(col) != after_row.get(col):
                            bystander_diffs.append(
                                {
                                    "id": op_tid,
                                    "status": "unintended_field_edit",
                                    "field": col,
                                    "before": before_row.get(col),
                                    "after": after_row.get(col),
                                }
                            )
                            violations.append(
                                {
                                    "code": "unintended_target_field_modified",
                                    "id": op_tid,
                                    "field": col,
                                    "before": before_row.get(col),
                                    "after": after_row.get(col),
                                    "message": (
                                        f"Target record {op_tid!r} non-target field {col!r} "
                                        f"silently changed from {before_row.get(col)!r} to {after_row.get(col)!r}."
                                    ),
                                }
                            )

            # 3) Verify all delete operations
            for op in delete_ops:
                op_tid = op["id"]
                assert op_tid is not None
                if before_usable and op_tid not in before_by_id:
                    violations.append(
                        {
                            "code": "delete_target_not_in_baseline",
                            "id": op_tid,
                            "message": f"Delete target {op_tid!r} did not exist in before.csv.",
                        }
                    )
                if op_tid in after_by_id:
                    violations.append(
                        {
                            "code": "intended_delete_still_present",
                            "id": op_tid,
                            "message": f"Delete target {op_tid!r} is still present in after.csv.",
                        }
                    )

        intended_failed = len(violations) > intended_violations_before
        evidence_checked.append(
            {
                "check": "intended_change",
                "status": "fail" if intended_failed else "pass",
                "detail": (
                    f"Intended '{action}' on target {target_id or '(by fields)'} "
                    + ("failed verification." if intended_failed else "verified in post-action export.")
                ),
            }
        )
    else:
        evidence_checked.append(
            {
                "check": "intended_change",
                "status": "unknown",
                "detail": "Intended change could not be evaluated due to missing/invalid intent or after.csv.",
            }
        )

    # --- 4. No-Duplicates Check (Policy-Configurable) ---
    dup_violations_before = len(violations)
    if after_usable:
        rows = after_info["rows"]
        cols = after_info["columns"]
        non_pk_cols = [c for c in cols if c != pk and c not in server_managed_cols]
        name_field = str(policy.get("name_field", "full_name"))
        dob_field = str(policy.get("dob_field", "dob"))
        phone_field = str(policy.get("phone_field", "phone"))
        allow_shared_phone = bool(
            policy.get("allow_shared_phone_with_distinct_name_or_dob", True)
        )

        has_name_col = name_field in cols
        has_dob_col = dob_field in cols
        has_phone_col = phone_field in cols

        for i in range(len(rows)):
            r1 = rows[i]
            id1 = r1.get(pk, f"row#{i + 2}")
            sig1 = tuple((c, norm_text(r1.get(c, ""))) for c in non_pk_cols)
            for j in range(i + 1, len(rows)):
                r2 = rows[j]
                id2 = r2.get(pk, f"row#{j + 2}")
                sig2 = tuple((c, norm_text(r2.get(c, ""))) for c in non_pk_cols)

                # 4a. Exact or whitespace/case-normalized full-row duplicate (excluding PK)
                if non_pk_cols and sig1 == sig2:
                    violations.append(
                        {
                            "code": "duplicate_record",
                            "ids": [id1, id2],
                            "message": (
                                f"Duplicate record detected: {id1!r} and {id2!r} have identical "
                                f"normalized non-key fields."
                            ),
                        }
                    )
                    continue

                # 4b. Same person identity (normalized name + DOB)
                if has_name_col and has_dob_col:
                    n1, n2 = norm_text(r1.get(name_field, "")), norm_text(r2.get(name_field, ""))
                    d1, d2 = norm_text(r1.get(dob_field, "")), norm_text(r2.get(dob_field, ""))
                    if n1 and d1 and n1 == n2 and d1 == d2:
                        violations.append(
                            {
                                "code": "duplicate_identity",
                                "ids": [id1, id2],
                                "message": (
                                    f"Duplicate identity detected: {id1!r} and {id2!r} share "
                                    f"normalized {name_field} ({r1.get(name_field)!r}) and {dob_field} ({r1.get(dob_field)!r})."
                                ),
                            }
                        )
                        continue

                # 4c. Phone uniqueness vs shared-family-phone rule
                if has_phone_col:
                    p1 = norm_phone(r1.get(phone_field, ""))
                    p2 = norm_phone(r2.get(phone_field, ""))
                    if p1 and p1 == p2:
                        if not allow_shared_phone:
                            violations.append(
                                {
                                    "code": "duplicate_phone",
                                    "ids": [id1, id2],
                                    "phone": r1.get(phone_field, ""),
                                    "message": (
                                        f"Strict phone uniqueness violated: {id1!r} and {id2!r} share "
                                        f"phone {r1.get(phone_field)!r} "
                                        f"(allow_shared_phone_with_distinct_name_or_dob=false)."
                                    ),
                                }
                            )
                        else:
                            n1 = norm_text(r1.get(name_field, "")) if has_name_col else ""
                            n2 = norm_text(r2.get(name_field, "")) if has_name_col else ""
                            d1 = norm_text(r1.get(dob_field, "")) if has_dob_col else ""
                            d2 = norm_text(r2.get(dob_field, "")) if has_dob_col else ""
                            distinct_name = bool(n1 and n2 and n1 != n2)
                            distinct_dob = bool(d1 and d2 and d1 != d2)
                            if distinct_name or distinct_dob:
                                policy_notes.append(
                                    f"Shared phone {r1.get(phone_field)!r} between {id1!r} and {id2!r} "
                                    f"allowed under policy 'allow_shared_phone_with_distinct_name_or_dob=true' "
                                    f"(distinct name/DOB)."
                                )
                            else:
                                violations.append(
                                    {
                                        "code": "duplicate_phone",
                                        "ids": [id1, id2],
                                        "phone": r1.get(phone_field, ""),
                                        "message": (
                                            f"Rows {id1!r} and {id2!r} share phone {r1.get(phone_field)!r} "
                                            f"without distinct {name_field} or {dob_field}."
                                        ),
                                    }
                                )

        dup_failed = len(violations) > dup_violations_before
        if dup_failed:
            dup_status = "fail"
            dup_detail = "Duplicate record or phone-uniqueness violation detected."
        elif not full_scope and require_full_scope:
            dup_status = "unknown"
            dup_detail = (
                f"No duplicates observed among {len(rows)} exported row(s), "
                f"but table-wide uniqueness cannot be verified under scope {scope!r}."
            )
        else:
            dup_status = "pass"
            dup_detail = (
                f"No prohibited duplicates across {len(rows)} row(s) "
                f"(allow_shared_phone_with_distinct_name_or_dob={allow_shared_phone})."
            )
        evidence_checked.append(
            {"check": "duplicate_detection", "status": dup_status, "detail": dup_detail}
        )
    else:
        evidence_checked.append(
            {
                "check": "duplicate_detection",
                "status": "unknown",
                "detail": "Duplicate detection skipped because after.csv is unavailable or lacks primary key.",
            }
        )

    # --- 5. No-Bystander-Corruption Check (Byte-for-Byte Exact Equality) ---
    bystander_violations_before = len(violations)
    if before_usable and after_usable and intent_valid:
        if action == "composite":
            exempt_ids = {
                op["id"] for op in composite_ops if op["action"] in {"update", "delete"} and op["id"] is not None
            }
        else:
            exempt_ids = {target_id} if (action in {"update", "delete"} and target_id is not None) else set()
        bystander_ids = [bid for bid in before_order if bid not in exempt_ids]
        shared_cols = [c for c in before_info["columns"] if c in after_info["columns"]]

        if full_scope:
            for bid in bystander_ids:
                before_row = before_by_id[bid]
                if bid not in after_by_id:
                    bystander_diffs.append(
                        {
                            "id": bid,
                            "status": "deleted",
                            "field": "*",
                            "before": before_row,
                            "after": None,
                        }
                    )
                    violations.append(
                        {
                            "code": "bystander_deleted",
                            "id": bid,
                            "message": f"Bystander record {bid!r} was silently deleted.",
                        }
                    )
                else:
                    after_row = after_by_id[bid]
                    for col in shared_cols:
                        bval = before_row[col]
                        aval = after_row[col]
                        if bval != aval:
                            bystander_diffs.append(
                                {
                                    "id": bid,
                                    "status": "modified",
                                    "field": col,
                                    "before": bval,
                                    "after": aval,
                                }
                            )
                            violations.append(
                                {
                                    "code": "bystander_modified",
                                    "id": bid,
                                    "field": col,
                                    "before": bval,
                                    "after": aval,
                                    "message": (
                                        f"Bystander record {bid!r} field {col!r} silently changed "
                                        f"from {bval!r} to {aval!r}."
                                    ),
                                }
                            )
            bystander_failed = len(violations) > bystander_violations_before
            if bystander_failed:
                evidence_checked.append(
                    {
                        "check": "bystander_preservation",
                        "status": "fail",
                        "detail": (
                            f"Collateral damage detected across {len(bystander_ids)} baseline bystander record(s)."
                        ),
                    }
                )
            elif before_info["row_count"] == 0 and require_non_empty:
                evidence_checked.append(
                    {
                        "check": "bystander_preservation",
                        "status": "unknown",
                        "detail": "0 baseline records available; collateral preservation unverified.",
                    }
                )
            else:
                evidence_checked.append(
                    {
                        "check": "bystander_preservation",
                        "status": "pass",
                        "detail": (
                            f"All {len(bystander_ids)} bystander record(s) verified byte-for-byte identical."
                        ),
                    }
                )
        elif active_only_scope:
            # Active-records-only export (common clinic EHR default):
            # Disappearance of an active bystander is a provable violation (FAIL),
            # but we cannot distinguish hard deletion from archiving, deactivation,
            # or chart merge without an audit log. Inactive/archived patients and
            # sub-record chart deletions remain unobserved (UNKNOWN if no violation).
            for bid in bystander_ids:
                before_row = before_by_id[bid]
                if bid not in after_by_id:
                    bystander_diffs.append(
                        {
                            "id": bid,
                            "status": "removed_from_active_list",
                            "field": "*",
                            "before": before_row,
                            "after": None,
                        }
                    )
                    violations.append(
                        {
                            "code": "bystander_removed_from_active_list",
                            "id": bid,
                            "message": (
                                f"Active bystander record {bid!r} disappeared from active-records export "
                                f"(cannot distinguish hard deletion from archiving, deactivation, or chart "
                                f"merge without an audit log)."
                            ),
                        }
                    )
                else:
                    after_row = after_by_id[bid]
                    for col in shared_cols:
                        bval = before_row[col]
                        aval = after_row[col]
                        if bval != aval:
                            bystander_diffs.append(
                                {
                                    "id": bid,
                                    "status": "modified",
                                    "field": col,
                                    "before": bval,
                                    "after": aval,
                                }
                            )
                            violations.append(
                                {
                                    "code": "bystander_modified",
                                    "id": bid,
                                    "field": col,
                                    "before": bval,
                                    "after": aval,
                                    "message": (
                                        f"Active bystander record {bid!r} field {col!r} silently changed "
                                        f"from {bval!r} to {aval!r}."
                                    ),
                                }
                            )
            bystander_failed = len(violations) > bystander_violations_before
            evidence_checked.append(
                {
                    "check": "bystander_preservation",
                    "status": "fail" if bystander_failed else "unknown",
                    "detail": (
                        f"Collateral damage detected among {len(bystander_ids)} active bystander record(s)."
                        if bystander_failed
                        else (
                            f"All {len(bystander_ids)} active bystander record(s) remained unchanged, "
                            f"but archived/inactive records and sub-record chart deletions were unobserved."
                        )
                    ),
                }
            )
        else:
            # Partial export: check any visible bystanders for corruption, mark absent ones unobserved
            unobserved_ids: list[str] = []
            observed_count = 0
            for bid in bystander_ids:
                if bid not in after_by_id:
                    unobserved_ids.append(bid)
                    continue
                observed_count += 1
                before_row = before_by_id[bid]
                after_row = after_by_id[bid]
                for col in shared_cols:
                    bval = before_row[col]
                    aval = after_row[col]
                    if bval != aval:
                        bystander_diffs.append(
                            {
                                "id": bid,
                                "status": "modified",
                                "field": col,
                                "before": bval,
                                "after": aval,
                            }
                        )
                        violations.append(
                            {
                                "code": "bystander_modified",
                                "id": bid,
                                "field": col,
                                "before": bval,
                                "after": aval,
                                "message": (
                                    f"Visible bystander record {bid!r} field {col!r} silently changed "
                                    f"from {bval!r} to {aval!r}."
                                ),
                            }
                        )
            if unobserved_ids:
                sample = ", ".join(unobserved_ids[:10])
                suffix = f" (+{len(unobserved_ids) - 10} more)" if len(unobserved_ids) > 10 else ""
                evidence_missing.append(
                    {
                        "check": "bystander_preservation",
                        "reason": (
                            f"{len(unobserved_ids)} baseline bystander record(s) ({sample}{suffix}) "
                            f"are absent from partial export (scope={scope!r})."
                        ),
                        "unknowable": (
                            "Whether unexported bystander records were silently edited, truncated, or deleted."
                        ),
                    }
                )
            bystander_failed = len(violations) > bystander_violations_before
            evidence_checked.append(
                {
                    "check": "bystander_preservation",
                    "status": "fail" if bystander_failed else "unknown",
                    "detail": (
                        f"Checked {observed_count} visible bystander(s); "
                        f"{len(unobserved_ids)} baseline bystander(s) unobserved under scope {scope!r}."
                    ),
                }
            )
    else:
        evidence_checked.append(
            {
                "check": "bystander_preservation",
                "status": "unknown",
                "detail": "Bystander preservation could not be verified due to missing baseline/after snapshot or primary key.",
            }
        )

    # --- 6. Final Verdict (Kleene K3: FAIL > UNKNOWN > PASS) ---
    if violations:
        verdict = "FAIL"
        summary = f"FAIL: {len(violations)} invariant violation(s) detected."
    elif evidence_missing:
        verdict = "UNKNOWN"
        summary = (
            f"UNKNOWN: No violation observed in available data, but {len(evidence_missing)} "
            f"required evidence condition(s) are missing; PASS is prohibited."
        )
    else:
        verdict = "PASS"
        summary = "PASS: Intended change verified; zero duplicates; all bystanders byte-for-byte identical."

    return {
        "tool": "agent-audit-library",
        "version": VERSION,
        "verdict": verdict,
        "exit_code": EXIT_CODES[verdict],
        "summary": summary,
        "scope": scope,
        "action": action,
        "policy": {
            "name": policy.get("name"),
            "primary_key": pk,
            "require_full_table_scope": require_full_scope,
            "require_non_empty_baseline": require_non_empty,
            "allow_shared_phone_with_distinct_name_or_dob": bool(
                policy.get("allow_shared_phone_with_distinct_name_or_dob", True)
            ),
            "strict_column_set": strict_cols,
        },
        "sha256": {
            "before": before_info["sha256"],
            "after": after_info["sha256"],
            "intent": intent_sha256,
            "policy": policy_sha256,
        },
        "inputs": {
            "before": {
                "path": before_info["path"],
                "sha256": before_info["sha256"],
                "row_count": before_info["row_count"],
                "columns": before_info["columns"],
            },
            "after": {
                "path": after_info["path"],
                "sha256": after_info["sha256"],
                "row_count": after_info["row_count"],
                "columns": after_info["columns"],
            },
            "intent": {"path": intent_path, "sha256": intent_sha256},
            "policy": {"path": policy_path, "sha256": policy_sha256},
        },
        "evidence_checked": evidence_checked,
        "evidence_missing": evidence_missing,
        "violations": violations,
        "bystander_diffs": bystander_diffs,
        "policy_notes": policy_notes,
    }


def audit_files(
    before_path: str | None,
    after_path: str | None,
    intent_path: str,
    policy_path: str | None = None,
    scope_override: str | None = None,
) -> dict[str, Any]:
    before_info = load_csv_file(before_path)
    after_info = load_csv_file(after_path)
    intent, intent_sha, intent_err = load_json_file(intent_path)
    policy, policy_sha, policy_err = load_json_file(policy_path) if policy_path else (None, None, None)

    return audit_tables(
        before_info,
        after_info,
        intent,
        policy,
        intent_path=intent_path,
        intent_sha256=intent_sha,
        intent_error=intent_err,
        policy_path=policy_path,
        policy_sha256=policy_sha,
        policy_error=policy_err,
        scope_override=scope_override,
    )


def format_text_report(result: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"VERDICT: {result['verdict']} (exit_code={result['exit_code']})")
    lines.append(f"SUMMARY: {result['summary']}")
    lines.append(
        f"SCOPE:   {result['scope']!r} | ACTION: {result['action']!r} | "
        f"POLICY: {result['policy']['name']} "
        f"(shared_phone_ok={result['policy']['allow_shared_phone_with_distinct_name_or_dob']})"
    )
    lines.append("")
    lines.append("SHA-256 RECEIPT:")
    for key in ("before", "after", "intent", "policy"):
        digest = result["sha256"].get(key)
        path = result["inputs"][key].get("path")
        if digest or path:
            lines.append(f"  {key:6s}: {digest or '(none)'}  {path or ''}".rstrip())

    lines.append("")
    lines.append("EVIDENCE CHECKED:")
    for item in result["evidence_checked"]:
        lines.append(f"  [{item['status'].upper():7s}] {item['check']}: {item['detail']}")

    if result["evidence_missing"]:
        lines.append("")
        lines.append("EVIDENCE MISSING / UNKNOWABLE:")
        for item in result["evidence_missing"]:
            lines.append(f"  - {item['check']}: {item['reason']}")
            lines.append(f"    Unknowable: {item['unknowable']}")

    if result["violations"]:
        lines.append("")
        lines.append("VIOLATIONS:")
        for v in result["violations"]:
            lines.append(f"  - [{v['code']}] {v['message']}")

    if result["bystander_diffs"]:
        lines.append("")
        lines.append("BYSTANDER DIFFS:")
        for d in result["bystander_diffs"]:
            lines.append(
                f"  - id={d['id']} status={d['status']} field={d['field']}: "
                f"{d['before']!r} -> {d['after']!r}"
            )

    if result["policy_notes"]:
        lines.append("")
        lines.append("POLICY NOTES:")
        for note in result["policy_notes"]:
            lines.append(f"  - {note}")

    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit.py",
        description=(
            "Deterministic CSV state auditor with three-valued verdicts "
            "(PASS=0, FAIL=1, UNKNOWN=2)."
        ),
    )
    parser.add_argument("--before", help="Path to pre-action CSV snapshot.")
    parser.add_argument("--after", required=True, help="Path to post-action CSV snapshot.")
    parser.add_argument("--intent", required=True, help="Path to intent JSON file.")
    parser.add_argument("--policy", help="Optional path to policy JSON file.")
    parser.add_argument(
        "--scope",
        help="Optional export scope override (e.g., full_table, new_record_only, partial_page).",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    result = audit_files(
        before_path=args.before,
        after_path=args.after,
        intent_path=args.intent,
        policy_path=args.policy,
        scope_override=args.scope,
    )
    if args.format == "json":
        print(json.dumps(result, indent=2, sort_keys=False))
    else:
        print(format_text_report(result))
    return int(result["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
