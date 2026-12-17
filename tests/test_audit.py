"""Comprehensive unit, parity, and adversarial test suite for agent-audit-library."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import audit  # noqa: E402

EXAMPLES = os.path.join(ROOT, "examples")
POLICY_CLINIC = os.path.join(EXAMPLES, "policy_clinic_default.json")
POLICY_STRICT = os.path.join(EXAMPLES, "policy_strict_unique_phone.json")

BASELINE_CSV = (
    "id,full_name,dob,phone,email,status\n"
    "P-1001,Elena Rostova,1978-03-15,555-0111,elena.rostova@example.invalid,active\n"
    "P-1002,Marcus Bell,1965-11-22,555-0124,marcus.bell@example.invalid,active\n"
    "P-1003,David Okafor,1991-06-08,555-0133,david.okafor@example.invalid,active\n"
    "P-1004,Rosa Delgado,1984-07-19,555-0142,rosa.delgado@example.invalid,active\n"
    "P-1005,Priya Nair,1972-09-30,555-0158,priya.nair@example.invalid,active\n"
)

MARIA_ROW = "P-1006,Maria Chen,1989-04-12,555-0199,maria.chen@example.invalid,active\n"

MARIA_INTENT = {
    "scope": "full_table",
    "action": "add",
    "primary_key": "id",
    "target": {
        "id": "P-1006",
        "fields": {
            "full_name": "Maria Chen",
            "dob": "1989-04-12",
            "phone": "555-0199",
            "email": "maria.chen@example.invalid",
            "status": "active",
        },
    },
}


def run_inline(
    before_csv: str,
    after_csv: str,
    intent: dict,
    policy: dict | None = None,
) -> dict:
    b_info = audit.parse_csv_bytes(before_csv.encode("utf-8"), path="<before>")
    a_info = audit.parse_csv_bytes(after_csv.encode("utf-8"), path="<after>")
    return audit.audit_tables(b_info, a_info, intent, policy)


class TestBundledExamples(unittest.TestCase):
    def _case(self, name: str, policy: str | None = POLICY_CLINIC) -> dict:
        d = os.path.join(EXAMPLES, name)
        return audit.audit_files(
            os.path.join(d, "before.csv"),
            os.path.join(d, "after.csv"),
            os.path.join(d, "intent.json"),
            policy_path=policy,
        )

    def test_case1_full_clean_pass(self) -> None:
        res = self._case("case1_full_clean")
        self.assertEqual(res["verdict"], "PASS")
        self.assertEqual(res["exit_code"], 0)
        self.assertEqual(res["violations"], [])
        self.assertEqual(res["evidence_missing"], [])
        self.assertEqual(res["bystander_diffs"], [])
        self.assertEqual(len(res["sha256"]["before"]), 64)
        self.assertEqual(len(res["sha256"]["after"]), 64)

    def test_case2_full_bystander_edit_fail(self) -> None:
        res = self._case("case2_full_bystander_edit")
        self.assertEqual(res["verdict"], "FAIL")
        self.assertEqual(res["exit_code"], 1)
        self.assertEqual(len(res["bystander_diffs"]), 1)
        diff = res["bystander_diffs"][0]
        self.assertEqual(diff["id"], "P-1003")
        self.assertEqual(diff["field"], "phone")
        self.assertEqual(diff["before"], "555-0133")
        self.assertEqual(diff["after"], "555-0138")

    def test_case3_and_case4_observability_indistinguishability(self) -> None:
        r3 = self._case("case3_partial_clean")
        r4 = self._case("case4_partial_bystander_edit")
        self.assertEqual(r3["verdict"], "UNKNOWN")
        self.assertEqual(r3["exit_code"], 2)
        self.assertEqual(r4["verdict"], "UNKNOWN")
        self.assertEqual(r4["exit_code"], 2)
        self.assertEqual(r3["sha256"]["before"], r4["sha256"]["before"])
        self.assertEqual(r3["sha256"]["after"], r4["sha256"]["after"])
        self.assertTrue(len(r3["evidence_missing"]) >= 2)
        self.assertTrue(len(r4["evidence_missing"]) >= 2)

    def test_case5_duplicate_on_retry_fail(self) -> None:
        res = self._case("case5_duplicate_on_retry")
        self.assertEqual(res["verdict"], "FAIL")
        self.assertEqual(res["exit_code"], 1)
        codes = {v["code"] for v in res["violations"]}
        self.assertIn("duplicate_record", codes)
        self.assertIn("unexpected_added_row", codes)

    def test_case6_shared_family_phone_policy_toggle(self) -> None:
        res_clinic = self._case("case6_shared_family_phone", POLICY_CLINIC)
        self.assertEqual(res_clinic["verdict"], "PASS")
        self.assertEqual(res_clinic["exit_code"], 0)
        self.assertTrue(any("555-0142" in n for n in res_clinic["policy_notes"]))

        res_strict = self._case("case6_shared_family_phone", POLICY_STRICT)
        self.assertEqual(res_strict["verdict"], "FAIL")
        self.assertEqual(res_strict["exit_code"], 1)
        codes = {v["code"] for v in res_strict["violations"]}
        self.assertIn("duplicate_phone", codes)

    def test_cli_exit_codes_and_json_output(self) -> None:
        cases = [
            ("case1_full_clean", POLICY_CLINIC, 0, "PASS"),
            ("case2_full_bystander_edit", POLICY_CLINIC, 1, "FAIL"),
            ("case3_partial_clean", POLICY_CLINIC, 2, "UNKNOWN"),
            ("case6_shared_family_phone", POLICY_STRICT, 1, "FAIL"),
        ]
        for case_name, pol, expected_rc, expected_verdict in cases:
            d = os.path.join(EXAMPLES, case_name)
            proc = subprocess.run(
                [
                    sys.executable,
                    os.path.join(ROOT, "audit.py"),
                    "--before",
                    os.path.join(d, "before.csv"),
                    "--after",
                    os.path.join(d, "after.csv"),
                    "--intent",
                    os.path.join(d, "intent.json"),
                    "--policy",
                    pol,
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, expected_rc, msg=proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["verdict"], expected_verdict)
            self.assertEqual(payload["exit_code"], expected_rc)
            self.assertIn("sha256", payload)


class TestAdversarialNoFalsePass(unittest.TestCase):
    def test_missing_id_column_before_and_after(self) -> None:
        no_id_before = "\n".join(line.split(",", 1)[1] for line in BASELINE_CSV.strip().splitlines()) + "\n"
        no_id_after = no_id_before + MARIA_ROW.split(",", 1)[1]

        res_both = run_inline(no_id_before, no_id_after, MARIA_INTENT)
        self.assertEqual(res_both["verdict"], "UNKNOWN")
        self.assertNotEqual(res_both["verdict"], "PASS")

        res_after_only = run_inline(BASELINE_CSV, no_id_after, MARIA_INTENT)
        self.assertEqual(res_after_only["verdict"], "UNKNOWN")

    def test_blank_and_duplicate_ids(self) -> None:
        blank_before = BASELINE_CSV.replace("P-1002,", ",")
        res = run_inline(blank_before, BASELINE_CSV + MARIA_ROW, MARIA_INTENT)
        self.assertEqual(res["verdict"], "UNKNOWN")

        dup_before = BASELINE_CSV.replace("P-1002,", "P-1001,")
        res = run_inline(dup_before, BASELINE_CSV + MARIA_ROW, MARIA_INTENT)
        self.assertEqual(res["verdict"], "UNKNOWN")

        blank_after = BASELINE_CSV + MARIA_ROW.replace("P-1006,", ",")
        res = run_inline(BASELINE_CSV, blank_after, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")

        dup_after = BASELINE_CSV + MARIA_ROW + MARIA_ROW
        res = run_inline(BASELINE_CSV, dup_after, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertIn("duplicate_primary_key_in_after", {v["code"] for v in res["violations"]})

    def test_duplicate_headers_and_ragged_rows(self) -> None:
        dup_hdr = BASELINE_CSV.replace("email,status", "phone,status")
        res = run_inline(dup_hdr, dup_hdr + MARIA_ROW, MARIA_INTENT)
        self.assertEqual(res["verdict"], "UNKNOWN")

        ragged_after = BASELINE_CSV + MARIA_ROW.rstrip("\n") + ",extra_cell\n"
        res = run_inline(BASELINE_CSV, ragged_after, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertIn("malformed_after_row", {v["code"] for v in res["violations"]})

        ragged_before = BASELINE_CSV.replace("555-0111,", "555-0111,extra,")
        res = run_inline(ragged_before, BASELINE_CSV + MARIA_ROW, MARIA_INTENT)
        self.assertEqual(res["verdict"], "UNKNOWN")

    def test_swapped_columns_headers_and_values(self) -> None:
        # Swapped header names without moving data
        swapped_hdr_after = (BASELINE_CSV + MARIA_ROW).replace("dob,phone", "phone,dob", 1)
        res = run_inline(BASELINE_CSV, swapped_hdr_after, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")

        # Swapped cell values on a single bystander
        swapped_cell_after = (BASELINE_CSV + MARIA_ROW).replace(
            "555-0124,marcus.bell@example.invalid",
            "marcus.bell@example.invalid,555-0124",
        )
        res = run_inline(BASELINE_CSV, swapped_cell_after, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertEqual({d["field"] for d in res["bystander_diffs"]}, {"phone", "email"})

    def test_column_reordering_with_matching_data_passes(self) -> None:
        # Legitimate CSV column permutation (headers AND data moved together)
        lines = (BASELINE_CSV + MARIA_ROW).strip().splitlines()
        reordered = []
        for line in lines:
            parts = line.split(",")
            # swap columns 2 (dob) and 3 (phone)
            parts[2], parts[3] = parts[3], parts[2]
            reordered.append(",".join(parts))
        res = run_inline(BASELINE_CSV, "\n".join(reordered) + "\n", MARIA_INTENT)
        self.assertEqual(res["verdict"], "PASS")

    def test_dropped_or_extra_columns_never_pass(self) -> None:
        dropped_after = "\n".join(
            line.rsplit(",", 1)[0] for line in (BASELINE_CSV + MARIA_ROW).strip().splitlines()
        ) + "\n"
        intent_no_status = json.loads(json.dumps(MARIA_INTENT))
        del intent_no_status["target"]["fields"]["status"]
        res = run_inline(BASELINE_CSV, dropped_after, intent_no_status)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertIn("schema_column_dropped", {v["code"] for v in res["violations"]})

        extra_after = "\n".join(
            (line + (",notes" if i == 0 else ","))
            for i, line in enumerate((BASELINE_CSV + MARIA_ROW).strip().splitlines())
        ) + "\n"
        res2 = run_inline(BASELINE_CSV, extra_after, MARIA_INTENT)
        self.assertEqual(res2["verdict"], "FAIL")
        self.assertIn("schema_column_added", {v["code"] for v in res2["violations"]})

    def test_whitespace_padding_caught_everywhere(self) -> None:
        # Trailing space on bystander phone
        ws_bystander = (BASELINE_CSV + MARIA_ROW).replace("555-0111", "555-0111 ")
        res = run_inline(BASELINE_CSV, ws_bystander, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertEqual(res["bystander_diffs"][0]["id"], "P-1001")

        # Leading space on target name
        ws_target = BASELINE_CSV + MARIA_ROW.replace("Maria Chen", " Maria Chen")
        res = run_inline(BASELINE_CSV, ws_target, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertIn("intended_field_mismatch", {v["code"] for v in res["violations"]})

        # Whitespace padded primary key
        ws_pk = (BASELINE_CSV + MARIA_ROW).replace("P-1003,", " P-1003 ,")
        res = run_inline(BASELINE_CSV, ws_pk, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")

        # Near-duplicate retry with whitespace/casing & formatted phone
        near_dup = (
            BASELINE_CSV
            + MARIA_ROW
            + "P-1007,  maria   chen ,1989-04-12,(555) 0199,MARIA.CHEN@example.invalid,active\n"
        )
        res = run_inline(BASELINE_CSV, near_dup, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        codes = {v["code"] for v in res["violations"]}
        self.assertTrue("duplicate_identity" in codes or "duplicate_record" in codes)

    def test_silent_deletion_and_one_digit_edit(self) -> None:
        # Silent deletion of P-1005
        del_after = "\n".join(
            line for line in (BASELINE_CSV + MARIA_ROW).splitlines() if not line.startswith("P-1005,")
        ) + "\n"
        res = run_inline(BASELINE_CSV, del_after, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertIn("bystander_deleted", {v["code"] for v in res["violations"]})

        # Subtle 1-digit phone edit on P-1005
        one_digit = (BASELINE_CSV + MARIA_ROW).replace("555-0158", "555-0159")
        res = run_inline(BASELINE_CSV, one_digit, MARIA_INTENT)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertEqual(res["bystander_diffs"][0]["before"], "555-0158")
        self.assertEqual(res["bystander_diffs"][0]["after"], "555-0159")

    def test_partial_scopes_and_missing_or_empty_baseline_never_pass(self) -> None:
        for bad_scope in ("new_record_only", "partial_page", "filtered_view", "", None):
            intent = json.loads(json.dumps(MARIA_INTENT))
            if bad_scope is None:
                del intent["scope"]
            else:
                intent["scope"] = bad_scope
            res = run_inline(BASELINE_CSV, BASELINE_CSV + MARIA_ROW, intent)
            self.assertEqual(res["verdict"], "UNKNOWN", msg=f"scope={bad_scope!r}")

        # Empty baseline (header only, 0 data rows)
        header_only = BASELINE_CSV.splitlines()[0] + "\n"
        res_empty = run_inline(header_only, header_only + MARIA_ROW, MARIA_INTENT)
        self.assertEqual(res_empty["verdict"], "UNKNOWN")

        # Missing before file on disk
        with tempfile.TemporaryDirectory() as td:
            after_p = os.path.join(td, "after.csv")
            intent_p = os.path.join(td, "intent.json")
            with open(after_p, "w", encoding="utf-8") as fh:
                fh.write(BASELINE_CSV + MARIA_ROW)
            with open(intent_p, "w", encoding="utf-8") as fh:
                json.dump(MARIA_INTENT, fh)
            res_missing = audit.audit_files(None, after_p, intent_p)
            self.assertEqual(res_missing["verdict"], "UNKNOWN")
            self.assertEqual(res_missing["exit_code"], 2)

    def test_partial_export_still_catches_visible_bystander_edit(self) -> None:
        intent = json.loads(json.dumps(MARIA_INTENT))
        intent["scope"] = "partial_page"
        partial_corrupted_after = (
            "id,full_name,dob,phone,email,status\n"
            "P-1003,David Okafor,1991-06-08,555-0138,david.okafor@example.invalid,active\n"
            + MARIA_ROW
        )
        res = run_inline(BASELINE_CSV, partial_corrupted_after, intent)
        self.assertEqual(res["verdict"], "FAIL")
        self.assertIn("bystander_modified", {v["code"] for v in res["violations"]})
        self.assertTrue(len(res["evidence_missing"]) > 0)

    def test_shared_phone_without_distinct_name_or_dob_fails(self) -> None:
        # Same person (same name + DOB + phone) added under clinic policy must FAIL
        after_same = (
            BASELINE_CSV
            + "P-1006,Rosa Delgado,1984-07-19,555-0142,other@example.invalid,active\n"
        )
        intent = {
            "scope": "full_table",
            "action": "add",
            "target": {
                "id": "P-1006",
                "fields": {
                    "full_name": "Rosa Delgado",
                    "dob": "1984-07-19",
                    "phone": "555-0142",
                },
            },
        }
        res = run_inline(BASELINE_CSV, after_same, intent)
        self.assertEqual(res["verdict"], "FAIL")


class TestArbitraryCsvAndCrudActions(unittest.TestCase):
    def test_arbitrary_non_clinic_schema(self) -> None:
        before = "sku,item_name,warehouse,qty\nSKU-1,Gauze,North,40\nSKU-2,Gloves,South,90\n"
        after_clean = before + "SKU-3,Swabs,North,120\n"
        after_dirty = before.replace(",40", ",39") + "SKU-3,Swabs,North,120\n"
        intent = {
            "scope": "full_table",
            "action": "add",
            "primary_key": "sku",
            "target": {"id": "SKU-3", "fields": {"item_name": "Swabs", "qty": "120"}},
        }
        self.assertEqual(run_inline(before, after_clean, intent)["verdict"], "PASS")
        res_dirty = run_inline(before, after_dirty, intent)
        self.assertEqual(res_dirty["verdict"], "FAIL")
        self.assertEqual(res_dirty["bystander_diffs"][0]["id"], "SKU-1")

    def test_add_without_explicit_target_id(self) -> None:
        intent = {
            "scope": "full_table",
            "action": "add",
            "target": {"fields": {"full_name": "Maria Chen", "phone": "555-0199"}},
        }
        res = run_inline(BASELINE_CSV, BASELINE_CSV + MARIA_ROW, intent)
        self.assertEqual(res["verdict"], "PASS")

    def test_update_and_delete_actions(self) -> None:
        upd_intent = {
            "scope": "full_table",
            "action": "update",
            "target": {"id": "P-1002", "fields": {"phone": "555-0177"}},
        }
        after_ok = BASELINE_CSV.replace("555-0124", "555-0177")
        self.assertEqual(run_inline(BASELINE_CSV, after_ok, upd_intent)["verdict"], "PASS")

        # Update silently corrupts another field on the target row
        after_bad_target = after_ok.replace("Marcus Bell", "Marcus B.")
        res_bad = run_inline(BASELINE_CSV, after_bad_target, upd_intent)
        self.assertEqual(res_bad["verdict"], "FAIL")
        self.assertIn("unintended_target_field_modified", {v["code"] for v in res_bad["violations"]})

        # Delete action
        del_intent = {
            "scope": "full_table",
            "action": "delete",
            "target": {"id": "P-1005", "fields": {"full_name": "Priya Nair"}},
        }
        after_del = "\n".join(
            l for l in BASELINE_CSV.splitlines() if not l.startswith("P-1005,")
        ) + "\n"
        self.assertEqual(run_inline(BASELINE_CSV, after_del, del_intent)["verdict"], "PASS")
        self.assertEqual(run_inline(BASELINE_CSV, BASELINE_CSV, del_intent)["verdict"], "FAIL")

    def test_utf8_bom_and_crlf(self) -> None:
        b_bytes = ("\ufeff" + BASELINE_CSV.replace("\n", "\r\n")).encode("utf-8")
        a_bytes = ("\ufeff" + (BASELINE_CSV + MARIA_ROW).replace("\n", "\r\n")).encode("utf-8")
        res = audit.audit_tables(
            audit.parse_csv_bytes(b_bytes, path="<before>"),
            audit.parse_csv_bytes(a_bytes, path="<after>"),
            MARIA_INTENT,
        )
        self.assertEqual(res["verdict"], "PASS")


class TestOfflineHtmlTool(unittest.TestCase):
    def test_html_constraints_and_zero_external_urls(self) -> None:
        html_path = os.path.join(ROOT, "audit.html")
        with open(html_path, "r", encoding="utf-8") as fh:
            html = fh.read()
        line_count = len(html.splitlines())
        self.assertLess(line_count, 400, f"audit.html has {line_count} lines (must be <400)")
        self.assertIn("Content-Security-Policy", html)
        self.assertIn("default-src 'none'", html)
        self.assertIsNone(re.search(r"https?://", html, re.IGNORECASE))
        self.assertIsNone(re.search(r"<script[^>]+src=", html, re.IGNORECASE))
        self.assertIsNone(re.search(r"<link[^>]+href=", html, re.IGNORECASE))

    def test_html_js_engine_parity_with_python(self) -> None:
        if not shutil.which("node"):
            self.skipTest("node not available for JS parity verification")
        html_path = os.path.join(ROOT, "audit.html")
        with open(html_path, "r", encoding="utf-8") as fh:
            html = fh.read()
        match = re.search(r"<script>(.*)</script>", html, re.DOTALL)
        self.assertIsNotNone(match)
        js_src = match.group(1)
        # Strip DOM wiring below function esc(...) and invoke CASES + runAudit directly
        core_js = js_src.split("function esc(")[0]
        driver = core_js + """
const out = [];
for (const c of CASES) {
  const res = runAudit(c.before, c.after, {
    scope: c.scope, action: c.action, pk: "id", targetId: c.targetId,
    targetFields: parseTargetFields(c.fields), allowSharedPhone: c.sharedPhone
  });
  out.push({ id: c.id, mode: "default", verdict: res.verdict });
}
const c6 = CASES[5];
const r6s = runAudit(c6.before, c6.after, {
  scope: c6.scope, action: c6.action, pk: "id", targetId: c6.targetId,
  targetFields: parseTargetFields(c6.fields), allowSharedPhone: false
});
out.push({ id: c6.id, mode: "strict", verdict: r6s.verdict });
const c1 = CASES[0];
const r1t = runAudit(c1.before, c1.after.replace("555-0111", "555-0111 "), {
  scope: c1.scope, action: c1.action, pk: "id", targetId: c1.targetId,
  targetFields: parseTargetFields(c1.fields), allowSharedPhone: true
});
out.push({ id: "tampered_ws", mode: "default", verdict: r1t.verdict });
console.log(JSON.stringify(out));
"""
        proc = subprocess.run(["node", "-e", driver], capture_output=True, text=True, check=True)
        results = json.loads(proc.stdout)
        expected = [
            {"id": "case1_full_clean", "mode": "default", "verdict": "PASS"},
            {"id": "case2_full_bystander_edit", "mode": "default", "verdict": "FAIL"},
            {"id": "case3_partial_clean", "mode": "default", "verdict": "UNKNOWN"},
            {"id": "case4_partial_bystander_edit", "mode": "default", "verdict": "UNKNOWN"},
            {"id": "case5_duplicate_on_retry", "mode": "default", "verdict": "FAIL"},
            {"id": "case6_shared_family_phone", "mode": "default", "verdict": "PASS"},
            {"id": "case6_shared_family_phone", "mode": "strict", "verdict": "FAIL"},
            {"id": "tampered_ws", "mode": "default", "verdict": "FAIL"},
        ]
        self.assertEqual(results, expected)


class TestServerManagedColumnsPolicy(unittest.TestCase):
    def test_server_managed_columns_allows_target_timestamp_but_catches_bystander_and_dups(self) -> None:
        before_csv = (
            "id,full_name,dob,phone,updated_at\n"
            "P-1,Alice Lin,1980-01-01,555-0101,2026-12-17T00:00:00Z\n"
            "P-2,Bob Chen,1975-05-05,555-0102,2026-12-17T00:00:00Z\n"
        ).encode("utf-8")
        after_ok = (
            "id,full_name,dob,phone,updated_at\n"
            "P-1,Alice Lin,1980-01-01,555-0199,2026-12-17T00:01:00Z\n"
            "P-2,Bob Chen,1975-05-05,555-0102,2026-12-17T00:00:00Z\n"
        ).encode("utf-8")
        after_bystander_ts = (
            "id,full_name,dob,phone,updated_at\n"
            "P-1,Alice Lin,1980-01-01,555-0199,2026-12-17T00:01:00Z\n"
            "P-2,Bob Chen,1975-05-05,555-0102,2026-12-17T00:01:00Z\n"
        ).encode("utf-8")
        intent = {
            "action": "update",
            "scope": "full_table",
            "target": {"id": "P-1", "fields": {"phone": "555-0199"}},
        }
        policy = {"server_managed_columns": ["updated_at"]}
        r_ok = audit.audit_tables(
            audit.parse_csv_bytes(before_csv), audit.parse_csv_bytes(after_ok), intent, policy
        )
        self.assertEqual(r_ok["verdict"], "PASS")
        r_bystander = audit.audit_tables(
            audit.parse_csv_bytes(before_csv), audit.parse_csv_bytes(after_bystander_ts), intent, policy
        )
        self.assertEqual(r_bystander["verdict"], "FAIL")


class TestActiveRecordsOnlyScope(unittest.TestCase):
    """Regression tests from pre-submission clinic owner feedback on deletion vs archiving."""

    def test_active_only_clean_returns_unknown_not_pass(self) -> None:
        before_csv = (
            "id,full_name,dob,phone\n"
            "P-1,Alice Lin,1980-01-01,555-0101\n"
            "P-2,Bob Chen,1975-05-05,555-0102\n"
        ).encode("utf-8")
        after_csv = (
            "id,full_name,dob,phone\n"
            "P-1,Alice Lin,1980-01-01,555-0101\n"
            "P-2,Bob Chen,1975-05-05,555-0102\n"
            "P-3,Cara Patel,1992-03-14,555-0103\n"
        ).encode("utf-8")
        intent = {
            "action": "add",
            "scope": "active_records_only",
            "target": {"id": "P-3", "fields": {"full_name": "Cara Patel", "phone": "555-0103"}},
        }
        res = audit.audit_tables(audit.parse_csv_bytes(before_csv), audit.parse_csv_bytes(after_csv), intent)
        self.assertEqual(res["verdict"], "UNKNOWN")
        self.assertTrue(any("archived/inactive" in m["unknowable"] for m in res["evidence_missing"]))

    def test_active_only_disappeared_bystander_fails_with_ambiguity_note(self) -> None:
        before_csv = (
            "id,full_name,dob,phone\n"
            "P-1,Alice Lin,1980-01-01,555-0101\n"
            "P-2,Bob Chen,1975-05-05,555-0102\n"
        ).encode("utf-8")
        after_csv = (
            "id,full_name,dob,phone\n"
            "P-1,Alice Lin,1980-01-01,555-0101\n"
            "P-3,Cara Patel,1992-03-14,555-0103\n"
        ).encode("utf-8")
        intent = {
            "action": "add",
            "scope": "active_records_only",
            "target": {"id": "P-3", "fields": {"full_name": "Cara Patel", "phone": "555-0103"}},
        }
        res = audit.audit_tables(audit.parse_csv_bytes(before_csv), audit.parse_csv_bytes(after_csv), intent)
        self.assertEqual(res["verdict"], "FAIL")
        codes = {v["code"] for v in res["violations"]}
        self.assertIn("bystander_removed_from_active_list", codes)


class TestCompositeAndAppendIntents(unittest.TestCase):
    def test_composite_add_update_append_passes_and_catches_erased_allergy(self) -> None:
        before_csv = (
            "id,full_name,dob,phone,notes,updated_at\n"
            "P-1,Alice Lin,1980-01-01,555-0101,Penicillin allergy,2026-12-17T00:00:00Z\n"
            "P-2,Bob Chen,1975-05-05,555-0102,No allergies,2026-12-17T00:00:00Z\n"
        ).encode("utf-8")
        after_ok = (
            "id,full_name,dob,phone,notes,updated_at\n"
            "P-1,Alice Lin,1980-01-01,555-0199,Penicillin allergy. Prefers SMS.,2026-12-17T00:01:00Z\n"
            "P-2,Bob Chen,1975-05-05,555-0102,No allergies,2026-12-17T00:00:00Z\n"
            "P-3,Sam Lin,2016-04-04,555-0199,Child intake,2026-12-17T00:01:00Z\n"
        ).encode("utf-8")
        after_erased = (
            "id,full_name,dob,phone,notes,updated_at\n"
            "P-1,Alice Lin,1980-01-01,555-0199,Prefers SMS.,2026-12-17T00:01:00Z\n"
            "P-2,Bob Chen,1975-05-05,555-0102,No allergies,2026-12-17T00:00:00Z\n"
            "P-3,Sam Lin,2016-04-04,555-0199,Child intake,2026-12-17T00:01:00Z\n"
        ).encode("utf-8")
        intent = {
            "action": "composite",
            "scope": "full_table",
            "operations": [
                {
                    "action": "update",
                    "target": {
                        "id": "P-1",
                        "fields": {"phone": "555-0199"},
                        "append_fields": {
                            "notes": {"must_preserve": ["Penicillin allergy"], "must_add": ["Prefers SMS"]}
                        },
                    },
                },
                {
                    "action": "add",
                    "target": {"fields": {"full_name": "Sam Lin", "dob": "2016-04-04", "phone": "555-0199"}},
                },
            ],
        }
        policy = {"server_managed_columns": ["updated_at"]}
        r_ok = audit.audit_tables(audit.parse_csv_bytes(before_csv), audit.parse_csv_bytes(after_ok), intent, policy)
        self.assertEqual(r_ok["verdict"], "PASS")
        r_bad = audit.audit_tables(audit.parse_csv_bytes(before_csv), audit.parse_csv_bytes(after_erased), intent, policy)
        self.assertEqual(r_bad["verdict"], "FAIL")
        self.assertIn("append_erased_existing_content", {v["code"] for v in r_bad["violations"]})


if __name__ == "__main__":
    unittest.main()
