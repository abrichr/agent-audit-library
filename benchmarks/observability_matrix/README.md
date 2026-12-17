# Benchmark C: The Small-Org Observability Matrix

**Project:** `agent-audit-library`  
**Verification Date:** `2026-12-17`  
**Files:** `matrix.json`, `matrix.csv`, `README.md`, `SHA256SUMS.txt`

---

## 1. Purpose and Methodology

Small clinics, allied health practices, nonprofits, legal aid offices, and tenant unions increasingly encounter AI assistants and workflow agents that edit client, patient, donor, or member records. When a 6-person non-engineering team asks *"What did the agent actually change, and did it touch anyone else's record?"*, independent verification depends on two concrete platform primitives:

1. **Before/after snapshot diffing:** Can staff export a complete, read-only tabular snapshot (CSV/JSON) containing stable record IDs and `updated_at` timestamps without developer API access?
2. **Native base-tier audit and deletion logs:** Does the base small-org pricing tier include an exportable, org-wide log of record insertions, modifications, and deletions—or is that log paywalled behind an Enterprise/Scale tier or locked exclusively to administrators?

### Scope and Selection
We audited **10 real software platforms** split evenly between:
- **5 Open-Source / Self-Hostable platforms:** Dolibarr, OpenEMR, CiviCRM, SuiteCRM, NocoDB.
- **5 Hosted SaaS platforms (small clinics & nonprofits):** Jane App, SimplePractice, Airtable, Action Network, Little Green Light.

### Four Objective Evaluation Criteria
For each platform, evaluated for a **6-person small organization on the vendor's base multi-user tier**:
1. **Non-admin / standard-user full-table read-only export (CSV/JSON) without developer API:** `Yes` | `Partial` | `Admin-only` | `Not confirmed in public docs`
2. **Stable record IDs and `updated_at` / modified timestamps in standard export:** `Yes` | `Partial` | `No` | `Not confirmed in public docs`
3. **Audit log / change & deletion history on base tier vs. Enterprise paywall:** `Included on base tier` | `Admin-only` | `Paid or Enterprise add-on` | `Not available` | `Not confirmed in public docs`
4. **Resulting `agent-audit-library` Observability Verdict:**
   - `VERIFIABLE` — Full read-only CSV/JSON with stable IDs plus change/deletion visibility available on the base tier.
   - `PARTIAL_SNAPSHOT` — Staff can diff before/after CSV snapshots on the base tier, but lack a general org-wide audit/deletion log or default modification timestamps (silent deletions or transient edits between snapshots may go undetected).
   - `PAYWALLED_OR_ADMIN_LOCKED` — Org-wide audit logs or full exports are gated behind an Enterprise/Scale paywall or restricted strictly to Administrator / Account Owner roles.
   - `FORCED_UNKNOWN` — Platform cannot export the relevant record set needed to rule out bystander edits.

### Integrity & Source Verification Standard
- Every cell cites live official vendor documentation URLs checked on `2026-12-17`.
- All 57 cited official URLs were tested via `curl -sI -L --max-time 8`: **50 of 57 returned HTTP 200 directly**, and **7 Zendesk-hosted help-center articles** (`support.simplepractice.com/hc/...` and `help.actionnetwork.org/hc/...`) returned HTTP 403 to automated `curl` requests due to WAF bot filtering and were verified directly from the official vendor domains via search retrieval (paired with HTTP 200 primary-domain pricing and API documentation).
- Any detail not explicitly confirmed in public vendor documentation is marked `Not confirmed in public docs` rather than inferred.

---

## 2. Headline Findings

Across **10 small-org platforms (5 open-source, 5 hosted SaaS)**:

- **Only 1 of 10 (10%) achieves `VERIFIABLE` on the base tier:** **CiviCRM** (`$0` open source)—and only after an administrator enables core *Detailed Logging* (off by default, requiring MySQL `TRIGGER` privileges) and configures custom CSV field mappings.
- **5 of 10 (50%) are `PAYWALLED_OR_ADMIN_LOCKED`**, splitting into two distinct barriers:
  - **2 of 10 (20%) paywall org-wide audit logs behind Enterprise/Scale tiers:** **Airtable** (*Enterprise Scale* only; unavailable on Free, Team `$20/seat/mo`, and Business `$45/seat/mo`; base-tier Revision History is explicitly non-exportable via UI or API) and **NocoDB** (*Scale* `$45/seat/mo` and *Enterprise* only—including on self-hosted deployments, omitted from free Community, Cloud Free, Plus `$12/seat`, and Business `$24/seat`).
  - **3 of 10 (30%) include native audit logs on the base tier but admin-lock full exports and org-wide audit logs:** **OpenEMR** (`admin/super` ACL), **Jane App** (*Account Owner / Full Access / Administrative*), and **SimplePractice** (*Account Owner / Practice Manager*). Notably, **all 3 clinic EHRs** avoid Enterprise audit paywalls due to HIPAA/PIPEDA/ONC compliance, but enforce admin-only access that prevents non-admin staff from running independent clinic-wide checks without administrator mediation.
- **4 of 10 (40%) land in `PARTIAL_SNAPSHOT`:** **Dolibarr**, **SuiteCRM**, **Action Network**, and **Little Green Light**. All four allow before/after CSV snapshot diffing on the base tier, but lack a general exportable org-wide change and deletion log in core/base UI (Dolibarr's unalterable `llx_blockedlog` covers payment registrations only; SuiteCRM's `View Change Log` is per-record UI for admin-flagged fields only; Little Green Light archives bulk deletes only; Action Network has no confirmed UI audit log).
- **0 of 10 (0%) are strictly `FORCED_UNKNOWN`** at the org level, because every platform provides at least partial or admin-mediated export tooling—though non-admin staff on the 4 `Admin-only` export platforms cannot rule out bystander edits without admin intervention.
- **Export metadata gap:** Only **1 of 10 (10%)**—**OpenEMR's** ONC §170.315(b)(10) EHI Export—explicitly confirms both stable record IDs (`id`, `uuid`, `pid`) and modification timestamps (`last_updated`) automatically in standard CSV exports. **5 of 10 (50%)** are `Partial`, **1 of 10 (10%)** (**Airtable**) is `No` by default (omits both `RECORD_ID()` and `Last modified time` unless a Creator manually adds visible columns), and **3 of 10 (30%)** (**NocoDB**, **Jane App**, **SimplePractice**) are `Not confirmed in public docs`.
- **Base-tier export access:** **4 of 10** allow standard non-admin full-table CSV/JSON export (`Yes`: CiviCRM, SuiteCRM, NocoDB, Airtable), **2 of 10** are `Partial` (Dolibarr, Little Green Light), and **4 of 10** are `Admin-only` (OpenEMR, Jane App, SimplePractice, Action Network).

---

## 3. Summary Observability Matrix

| Platform | Category | Base Tier Checked | 1. Non-Admin Full CSV/JSON Export | 2. Stable IDs & `updated_at` in Export | 3. Audit / Delete Log on Base Tier | Snapshot Diff? | Native General Audit Log? | 4. Observability Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| **Dolibarr** | Open-Source | Core GPLv3 (`$0`) | Partial | Partial | Paid or Enterprise add-on *(core `llx_blockedlog` covers payments only)* | Yes | No | `PARTIAL_SNAPSHOT` |
| **OpenEMR** | Open-Source | Core GPLv3 (`$0`, v8.6.0 B10) | Admin-only | Yes (`id`, `uuid`, `pid`, `last_updated`) | Admin-only *(included at `$0`, restricted to `admin/super` ACL)* | Yes *(admin)* | Yes *(admin)* | `PAYWALLED_OR_ADMIN_LOCKED` |
| **CiviCRM** | Open-Source | Core AGPLv3 (`$0`) | Yes | Partial *(custom mapping for ID/dates)* | Included on base tier *(Detailed Logging off by default; requires MySQL trigger privilege)* | Yes | Yes *(when enabled)* | `VERIFIABLE` |
| **SuiteCRM** | Open-Source | Core AGPLv3 (`$0`, v8.x) | Yes | Partial *(`ID` confirmed; `date_modified` not confirmed in export doc)* | Included on base tier *(per-record UI `View Change Log` for audited fields only; no UI delete/CSV audit export)* | Yes | No *(field-level UI only)* | `PARTIAL_SNAPSHOT` |
| **NocoDB** | Open-Source / Cloud | Community (`$0`) / Cloud Free / Plus (`$12/seat`) | Yes | Not confirmed in public docs | Paid or Enterprise add-on *(Scale `$45/seat/mo` & Enterprise, incl. self-hosted; owner-only)* | Yes | No *(on base tier)* | `PAYWALLED_OR_ADMIN_LOCKED` |
| **Jane App** | Hosted SaaS | Practice (`CAD $79/mo` + staff) | Admin-only | Not confirmed in public docs | Admin-only *(included on all plans; clinic-wide view requires Owner / Full Access / Admin)* | Yes *(admin)* | Yes *(admin)* | `PAYWALLED_OR_ADMIN_LOCKED` |
| **SimplePractice** | Hosted SaaS | Plus (`$99/mo` + `$74`/clinician) | Admin-only | Not confirmed in public docs | Admin-only *(included on base plans; practice-wide History & HIPAA Audit Log admin-locked)* | No *(notes export as PDF)* | Yes *(admin)* | `PAYWALLED_OR_ADMIN_LOCKED` |
| **Airtable** | Hosted SaaS | Team (`$20/seat/mo` annual) | Yes *(per-table view)* | No *(omits `RECORD_ID()` & `Last modified time` by default)* | Paid or Enterprise add-on *(Enterprise Scale only; base Revision History non-exportable)* | Yes *(after schema setup)* | No *(on base tier)* | `PAYWALLED_OR_ADMIN_LOCKED` |
| **Action Network** | Hosted SaaS | Free / Movement (`$15/mo` min) | Admin-only *(`Reports` + `Activists` group admin)* | Partial *(selectable `Unique ID`; no confirmed default `modified_date` in UI CSV)* | Not confirmed in public docs | Yes *(with perms)* | No | `PARTIAL_SNAPSHOT` |
| **Little Green Light** | Hosted SaaS | Base (`$45/mo`, ≤2,500 records, all features) | Partial *(Comprehensive Export ZIP; exact non-admin role gate unconfirmed)* | Partial *(`LGL Constituent ID` confirmed; `updated_at` unconfirmed)* | Not confirmed in public docs *(6-mo bulk-delete backup; single delete has brief undo only)* | Yes | No | `PARTIAL_SNAPSHOT` |

---

## 4. Items Explicitly Marked `Not confirmed in public docs`

To maintain zero speculation, the following **5 cells** (across 5 platforms) are explicitly recorded as `Not confirmed in public docs`:

1. **NocoDB — Criterion 2 (`stable_ids_and_updated_at`):** Public *Upload & Download* docs confirm CSV/JSON/Excel export and separate docs confirm system fields (`Created Time`, `Last Modified Time`), but do not explicitly confirm whether hidden `Id` and `UpdatedAt` system fields are included automatically in standard CSV/JSON downloads.
2. **Jane App — Criterion 2 (`stable_ids_and_updated_at`):** Public *Patient List* and *Exporting Reports* docs confirm CSV/XLSX report exports with contact details and medical alerts, but do not confirm whether stable internal patient IDs and `updated_at` timestamps appear in exported files.
3. **SimplePractice — Criterion 2 (`stable_ids_and_updated_at`):** Public support docs for *Client details* reports and *Data exports* do not confirm stable internal record IDs or `updated_at` timestamps in standard CSV exports.
4. **Action Network — Criterion 3 (`audit_log_on_base_tier`):** Public documentation confirms report generation history and API `DELETE`, but does not confirm whether any system-wide user-facing audit or deletion history log exists on Free, Movement, or Network tiers.
5. **Little Green Light — Criterion 3 (`audit_log_on_base_tier`):** Public documentation confirms 6-month restorable archives for bulk constituent deletions and a brief undo toast for single deletions, but does not confirm a system-wide field-level change or single-deletion audit log.

*(Additionally, under Criterion 1 for Little Green Light and Criterion 2 for Dolibarr/CiviCRM/SuiteCRM/Action Network/Little Green Light, specific sub-details not confirmed in public docs are explicitly noted in `matrix.json`.)*

---

## 5. Procurement Clauses Derived from These Findings

Small clinics, nonprofits, unions, and grantmakers procuring SaaS or self-hosted platforms for workflows that may involve AI agents can adopt the following four concrete procurement clauses—each directly addressing an empirical gap observed above:

1. **No Enterprise Paywall on Basic Change & Deletion Audit Logs** *(addresses Airtable, NocoDB, Dolibarr)*:
   > *"The Vendor shall provide an exportable (CSV or JSON), timestamped, org-wide audit log of all record creations, field modifications, bulk operations, and deletions—attributing actor identity (human user, API token, or automation/agent)—on the base multi-user tier at no Enterprise or Scale-tier surcharge."*
2. **Deterministic Export Schema with Stable IDs and Modification Timestamps** *(addresses Airtable, NocoDB, Jane App, SimplePractice, Action Network, Little Green Light)*:
   > *"Every standard tabular export (CSV or JSON) of core record tables shall include, by default and without requiring manual formula workarounds, (a) each record's immutable internal primary key/UUID and (b) its UTC `created_at` and `updated_at` timestamps."*
3. **Dedicated Read-Only Auditor Role (Separation of Duty)** *(addresses OpenEMR, Jane App, SimplePractice, Action Network)*:
   > *"The platform shall support a least-privilege, read-only Auditor role (distinct from super-admin / billing owner and write-capable staff or AI agents) authorized to export full-table snapshots and read/export the org-wide audit log without holding write or deletion privileges."*
4. **Non-Destructive Deletion Visibility & Minimum Retention** *(addresses SuiteCRM, Little Green Light, Dolibarr, Action Network)*:
   > *"Both single-record and bulk deletions shall generate persistent audit-log tombstones (record ID, actor, timestamp, and pre-deletion snapshot or hash) retained and exportable for at least 90 days on the base tier, preventing silent deletions between periodic snapshots."*

---

## 6. Verified Official Source URLs

All URLs were checked on `2026-12-17`. Status `[200]` indicates direct HTTP 200 verification via `curl -sI -L --max-time 8`; status `[403*]` indicates a Zendesk-hosted official vendor Help Center URL that blocks automated `curl` requests via WAF and was verified directly from the official vendor domain via search retrieval.

### Dolibarr
- `[200]` https://wiki.dolibarr.org/index.php/Module_Exports_En
- `[200]` https://wiki.dolibarr.org/index.php/Table_llx_user
- `[200]` https://wiki.dolibarr.org/index.php/Module_Unalterable_Archives_-_Logs
- `[200]` https://wiki.dolibarr.org/index.php/Module_Agenda_En
- `[200]` https://wiki.dolibarr.org/index.php/Module_Syslog_(developer)

### OpenEMR
- `[200]` https://www.open-emr.org/wiki/index.php/OpenEMR_8.6.0_B10
- `[200]` https://www.open-emr.org/documentation/8.6.0/b10/
- `[200]` https://www.open-emr.org/documentation/8.6.0/b10/tables/patient_data.html
- `[200]` https://www.open-emr.org/wiki/index.php/3.1_Auditing_in_OpenEMR
- `[200]` https://www.open-emr.org/wiki/index.php/4._Audit_Control

### CiviCRM
- `[200]` https://docs.civicrm.org/user/en/latest/common-workflows/exporting-your-contacts/
- `[200]` https://civicrm.org/extensions/export-permission
- `[200]` https://docs.civicrm.org/user/en/latest/initial-set-up/change-logging/
- `[200]` https://docs.civicrm.org/sysadmin/en/latest/setup/logging/
- `[200]` https://docs.civicrm.org/user/en/latest/initial-set-up/permissions-and-access-control/

### SuiteCRM
- `[200]` https://docs.suitecrm.com/8.x/user/core-concepts/record-management/
- `[200]` https://docs.suitecrm.com/admin/administration-panel/roles-and-security-groups/
- `[200]` https://docs.suitecrm.com/user/core-concepts/views/
- `[200]` https://store.suitecrm.com/docs/advanced-audit-log/admin-guide

### NocoDB
- `[200]` https://nocodb.com/docs/product/tables/table-operations/download
- `[200]` https://nocodb.com/docs/product/collaboration/roles-and-permissions
- `[200]` https://nocodb.com/docs/workflows/scripts/examples/demo/field-system
- `[200]` https://nocodb.com/docs/product/workspaces/workspace-audit
- `[200]` https://nocodb.com/docs/product/tables/records/expand-record
- `[200]` https://nocodb.com/pricing

### Jane App
- `[200]` https://jane.app/guide/exporting-reports-and-customizing-them-in-excel
- `[200]` https://jane.app/guide/how-to-view-the-patient-list-report-in-jane
- `[200]` https://jane.app/guide/preparing-your-patient-list-for-import
- `[200]` https://jane.app/guide/activity-log
- `[200]` https://jane.app/guide/staff-access-levels
- `[200]` https://jane.app/pricing

### SimplePractice
- `[200]` https://www.simplepractice.com/pricing/
- `[403*]` https://support.simplepractice.com/hc/en-us/articles/207625506-Exporting-client-information-through-data-exports
- `[403*]` https://support.simplepractice.com/hc/en-us/articles/46494400564237-Exporting-your-reports
- `[403*]` https://support.simplepractice.com/hc/en-us/articles/13218379819661-Understanding-your-clients-and-appointments-reports
- `[403*]` https://support.simplepractice.com/hc/en-us/articles/360033930231-Tracking-changes-and-viewing-account-activity

### Airtable
- `[200]` https://support.airtable.com/articles/5450095623-airtable-base-permissions
- `[200]` https://support.airtable.com/articles/5189551686-getting-started-with-airtable-views
- `[200]` https://support.airtable.com/articles/4688931572-finding-airtable-ids
- `[200]` https://support.airtable.com/articles/3423064340-last-modified-time-and-last-modified-by-fields-in-airtable
- `[200]` https://support.airtable.com/articles/3516802427-record-level-revision-history-in-airtable
- `[200]` https://support.airtable.com/articles/1665450173-accessing-enterprise-audit-logs-in-airtable
- `[200]` https://support.airtable.com/articles/7344195209-ediscovery-apis-in-airtable
- `[200]` https://support.airtable.com/articles/2277136852-airtable-plans-overview

### Action Network
- `[200]` https://actionnetwork.org/get-started
- `[200]` https://actionnetwork.org/docs/v2/people
- `[200]` https://actionnetwork.org/docs/tutorials/delete/
- `[403*]` https://help.actionnetwork.org/hc/en-us/articles/203846735-Viewing-and-downloading-reports
- `[403*]` https://help.actionnetwork.org/hc/en-us/articles/203113119-Choosing-the-data-to-pull-for-reports
- `[403*]` https://help.actionnetwork.org/hc/en-us/articles/203113319-Setting-group-administrator-permissions

### Little Green Light
- `[200]` https://help.littlegreenlight.com/article/459-create-a-comprehensive-export-of-your-database
- `[200]` https://help.littlegreenlight.com/article/128-common-reports-and-how-to-create-them
- `[200]` https://help.littlegreenlight.com/article/56-making-bulk-changes-to-your-data
- `[200]` https://help.littlegreenlight.com/article/164-team-member-user-roles-and-permissions
- `[200]` https://help.littlegreenlight.com/article/458-delete-constituents-from-your-account
- `[200]` https://help.littlegreenlight.com/article/68-how-do-i-delete-a-constituent
- `[200]` https://help.littlegreenlight.com/article/591-pricing-for-little-green-light
