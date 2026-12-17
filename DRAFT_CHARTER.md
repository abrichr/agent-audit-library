# Governance Charter — `agent-audit-library`

> **STATUS: DRAFT — FOR PANEL REVISION AND REPLACEMENT**
>
> This document is an initial governance seed. Once seated, the Panel has full authority to amend, rewrite, or replace this charter by simple majority vote without founder or vendor approval.

## 1. Purpose

`agent-audit-library` exists to give non-technical frontline staff, patients, and clients deterministic, offline-verifiable evidence about whether an automated software agent safely modified a record system—without trusting vendor claims or opaque model judges.

## 2. Panel Composition (5 Paid Seats, Zero Vendor Votes)

Rule governance is held by a **5-seat paid Panel**:

| Seat | Constituency | Votes |
| --- | --- | --- |
| Seats 1–2 | Frontline intake staff (e.g., community clinic, legal aid, or social-service workers) | 2 |
| Seats 3–4 | Affected clients or patients whose records are handled by intake systems | 2 |
| Seat 5 | University cybersecurity clinic practitioner | 1 |
| Founder / Vendors | Project founder, MLDSAI Inc., OpenAdapt, and any AI or EHR vendor | **0** |

- All five panelists are compensated for meeting preparation, rule review, and testing time.
- Neither the founder nor any commercial vendor holds a vote, tie-breaker, or veto.
- Quorum requires at least 4 of 5 seated panelists, including at least one intake staff member and one affected client/patient.

## 3. Binding Authority

By majority vote of seated panelists, the Panel holds binding authority to:

1. **Accept, modify, or reject** any audit rule, default policy (such as shared-family-phone exceptions), or observability requirement.
2. **Appoint, review, or remove** independent release maintainers with commit and release-signing authority over the canonical repository.
3. **Revise or replace** this charter, including seat terms, conflict disclosures, and release cadence.

## 4. Public Objection and Dissent Process

- Any panelist, frontline worker, client, researcher, or member of the public may file a written objection to an existing or proposed rule.
- Before a contested rule is adopted or retired, the Panel records the rationale, the vote count, and any dissenting position.
- **Mandatory publication:** Every contested rule, formal objection, vote outcome, and dissenting opinion is published in the public repository with personally identifying details removed to protect staff and client privacy.

## 5. Founder and Vendor Conflict-of-Interest Firewall

- **Audited first:** MLDSAI Inc. and OpenAdapt are audited first under the exact same rules and observability standards as any third-party system.
- **No suppression:** All adverse audit results, failures, and `UNKNOWN` observability findings affecting MLDSAI Inc. or OpenAdapt are published openly. Neither MLDSAI Inc., the founder, nor any vendor may suppress, delay, edit, or veto an adverse test case, benchmark report, or release.
- **Funding firewall:** Any sponsoring or funding organization receives zero special governance rights, zero pre-publication veto, and zero exemption from audit rules.

## 6. Open Licensing and Archival Fallback

- **Code:** Licensed under the **MIT License** (`LICENSE`).
- **Rules, policies, governance records, and documentation:** Licensed under **Creative Commons Attribution 4.0 International (CC BY 4.0)**.
- **Archival fallback:** Because all source code (MIT) and governance/rule artifacts (CC BY 4.0) are openly licensed with zero proprietary dependencies, the Panel or any independent maintainer may mirror, relocate, or fork the canonical repository at any time without permission if the initial host ceases operation or breaches this charter.
