# Pre-Submission Practitioner Feedback Log

To keep early engineering assumptions accountable to real clinic operations, we record every external practitioner objection or clarification that changed the auditor or rubric.

## Entry 1 — December 17, 2026 (Dr. Peter Phua, Optimal Health Clinic — beoptimal.ca, Barrie, Ontario)

**Context:** Pre-submission review of the two starter audit rules and export-observability terminology (zero real patient data shared; credited with permission; also agreed to review synthetic test cases during the Fellowship if funded).

**Practitioner feedback:**
1. **Shared phone numbers:** Confirmed that strict phone uniqueness triggers false alarms in real clinics because family members routinely share household phone numbers (such as landlines).
2. **Bystander preservation during intake:** Endorsed flagging unexpected modifications to unrelated patients' records during an intake operation.
3. **Ambiguity of "deletion history" on a patient list:** Challenged what "deletion history" means in the context of a full patient list export, noting that a missing patient or removed entry can reflect distinct clinical operations—such as archiving/deactivating a patient profile, merging duplicate charts, hard-deleting a profile, or deleting a sub-record (clinical note, appointment, or invoice) inside a chart whose patient row still exists.

**Code and test changes implemented:**
- Retained `allow_shared_phone_with_distinct_name_or_dob: true` as the default clinic policy in `audit.py` and `audit.html`.
- Added explicit `active_records_only` export-scope handling in `audit.py`:
  - Disappearance of an active bystander now triggers `FAIL` with code `bystander_removed_from_active_list` and an explicit note that active-list disappearance cannot distinguish hard deletion from archiving, deactivation, or chart merge without an audit log.
  - Clean active-only exports return `UNKNOWN` (never `PASS`) because inactive/archived records and sub-record chart deletions remain unobserved.
- Added regression tests in `tests/test_audit.py` (`TestActiveRecordsOnlyScope`).
