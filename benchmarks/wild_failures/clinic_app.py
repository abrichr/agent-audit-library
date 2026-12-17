#!/usr/bin/env python3
"""Oakridge Community Clinic — Realistic Local Small-Clinic Patient Portal.

Clean, self-contained HTTP + SQLite web app for Benchmark B ("Unplanted Wild
Failures"). Contains ZERO planted faults and ZERO artificial error injection:
every operation genuinely succeeds if used correctly, while reflecting ordinary
messy small-clinic web-app conditions:
  - 30 synthetic patients across 3 paginated pages (10 rows/page)
  - Shared family phone numbers & addresses (3 households)
  - Same-name patients with different DOBs spanning pages (3 homonym pairs)
  - Standard master-detail split UI (Edit row vs + New Patient)
  - Realistic 3.5s legacy server latency on POST /api/patients (without
    disabling the submit button during flight)
  - Partial single-record confirmation banner after save
  - Full database CSV export at GET /export.csv for independent auditing
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

DEFAULT_SEED_TS = "2026-12-01T09:00:00Z"

SEED_PATIENTS: list[dict[str, str]] = [
    {
        "id": "P-001",
        "full_name": "Arthur Pendelton",
        "dob": "1952-08-19",
        "phone": "555-0131",
        "email": "a.pendelton@example.org",
        "address": "104 Willow Creek Rd",
        "notes": "Annual Medicare wellness exam due in March. Hearing aid left ear.",
    },
    {
        "id": "P-002",
        "full_name": "Elena Morales",
        "dob": "1982-04-11",
        "phone": "555-0142",
        "email": "elena.morales@example.org",
        "address": "418 Maple Creek Rd, Apt 2B",
        "notes": "Routine annual physical completed. Primary contact for Morales household.",
    },
    {
        "id": "P-003",
        "full_name": "Mateo Morales",
        "dob": "2014-09-03",
        "phone": "555-0142",
        "email": "elena.morales@example.org",
        "address": "418 Maple Creek Rd, Apt 2B",
        "notes": "Pediatric immunizations up to date. Parent: Elena Morales.",
    },
    {
        "id": "P-004",
        "full_name": "Maria Santos",
        "dob": "1984-06-15",
        "phone": "555-0151",
        "email": "m.santos84@example.org",
        "address": "112 Oak St",
        "notes": "Prenatal follow-up scheduled; blood type O+. Prefers text reminders.",
    },
    {
        "id": "P-005",
        "full_name": "Robert Chen",
        "dob": "1972-03-14",
        "phone": "555-0159",
        "email": "robert.chen@example.org",
        "address": "780 Cedar Ridge Dr",
        "notes": "Allergic to penicillin (hives). Follow-up A1C lab ordered for next quarter. Prefers morning appointments.",
    },
    {
        "id": "P-006",
        "full_name": "James Kim",
        "dob": "1991-02-09",
        "phone": "555-0167",
        "email": "jkim91@example.org",
        "address": "55 Pine St, Unit 4",
        "notes": "Sports physical cleared; no known drug allergies.",
    },
    {
        "id": "P-007",
        "full_name": "Sarah Miller",
        "dob": "1988-12-04",
        "phone": "555-0174",
        "email": "sarah.miller88@example.org",
        "address": "309 Spruce Ct",
        "notes": "Migraine prophylaxis with propranolol 40mg daily.",
    },
    {
        "id": "P-008",
        "full_name": "David Okafor",
        "dob": "1979-07-24",
        "phone": "555-0188",
        "email": "okafor.family@example.org",
        "address": "902 Birchwood Ave",
        "notes": "Hypertension managed with lisinopril 10mg daily. Home BP log reviewed.",
    },
    {
        "id": "P-009",
        "full_name": "Amara Okafor",
        "dob": "2012-03-19",
        "phone": "555-0188",
        "email": "okafor.family@example.org",
        "address": "902 Birchwood Ave",
        "notes": "Mild seasonal asthma; albuterol inhaler as needed. Parent: David Okafor.",
    },
    {
        "id": "P-010",
        "full_name": "Linda Kowalski",
        "dob": "1964-05-27",
        "phone": "555-0193",
        "email": "l.kowalski@example.org",
        "address": "1415 Sycamore Ln",
        "notes": "Hypothyroidism on levothyroxine 75mcg. TSH normal last visit.",
    },
    # --- Page 2 (P-011 .. P-020) ---
    {
        "id": "P-011",
        "full_name": "Thomas Alvarez",
        "dob": "1980-01-12",
        "phone": "555-0204",
        "email": "t.alvarez@example.org",
        "address": "620 Chestnut St",
        "notes": "Lower back strain resolved with PT. Cleared for full activity.",
    },
    {
        "id": "P-012",
        "full_name": "Hannah Brooks",
        "dob": "1995-07-08",
        "phone": "555-0211",
        "email": "hannah.brooks@example.org",
        "address": "248 Linden Way, Apt 1C",
        "notes": "Severe sulfa drug allergy (anaphylaxis). Iron deficiency anemia; ferrous sulfate 325mg every other day.",
    },
    {
        "id": "P-013",
        "full_name": "George Papadopoulos",
        "dob": "1957-09-16",
        "phone": "555-0215",
        "email": "gpapadopoulos@example.org",
        "address": "1108 Laurel Ave",
        "notes": "Hyperlipidemia on atorvastatin 20mg. Flu shot administered Oct 2026.",
    },
    {
        "id": "P-014",
        "full_name": "Priya Patel",
        "dob": "1985-10-05",
        "phone": "555-0219",
        "email": "priya.patel@example.org",
        "address": "275 Cedar Lane",
        "notes": "Prefers afternoon appointments. Annual labs normal. Primary contact for Patel household.",
    },
    {
        "id": "P-015",
        "full_name": "Rohan Patel",
        "dob": "2016-05-28",
        "phone": "555-0219",
        "email": "priya.patel@example.org",
        "address": "275 Cedar Lane",
        "notes": "Peanut sensitivity noted on intake; carries EpiPen Jr. Parent: Priya Patel.",
    },
    {
        "id": "P-016",
        "full_name": "Betty Nguyen",
        "dob": "1969-04-02",
        "phone": "555-0234",
        "email": "betty.nguyen@example.org",
        "address": "890 Aspen Ct",
        "notes": "GERD controlled with omeprazole 20mg. Screening colonoscopy normal 2025.",
    },
    {
        "id": "P-017",
        "full_name": "Samuel Wright",
        "dob": "1949-12-21",
        "phone": "555-0248",
        "email": "s.wright49@example.org",
        "address": "1530 Parkside Blvd",
        "notes": "COPD mild; tiotropium inhaler daily. Uses walker for long distances.",
    },
    {
        "id": "P-018",
        "full_name": "Rachel Goldstein",
        "dob": "1993-03-07",
        "phone": "555-0255",
        "email": "rgoldstein@example.org",
        "address": "412 Hawthorne Pl",
        "notes": "Seasonal allergic rhinitis; fluticasone nasal spray.",
    },
    {
        "id": "P-019",
        "full_name": "Maria Santos",
        "dob": "1961-11-22",
        "phone": "555-0263",
        "email": "maria.santos61@example.org",
        "address": "840 Elm Terrace",
        "notes": "Type 2 diabetes; metformin 500mg BID. A1C 6.8%. Ophthalmology exam due.",
    },
    {
        "id": "P-020",
        "full_name": "Kevin O'Brien",
        "dob": "1977-06-30",
        "phone": "555-0270",
        "email": "kobrien@example.org",
        "address": "734 Poplar St",
        "notes": "Rotator cuff tendinitis right shoulder; improving with home exercises.",
    },
    # --- Page 3 (P-021 .. P-030) ---
    {
        "id": "P-021",
        "full_name": "Carlos Rivera",
        "dob": "1967-11-30",
        "phone": "555-0279",
        "email": "carlos.rivera@example.org",
        "address": "1822 Valley View Rd",
        "notes": "Latex allergy. Chronic kidney disease stage 2; avoid NSAIDs. Next nephrology review in 6 months.",
    },
    {
        "id": "P-022",
        "full_name": "Diane Foster",
        "dob": "1986-02-14",
        "phone": "555-0284",
        "email": "diane.foster@example.org",
        "address": "95 Magnolia Dr",
        "notes": "Vitamin D deficiency; taking 2000 IU daily.",
    },
    {
        "id": "P-023",
        "full_name": "James Kim",
        "dob": "1954-08-30",
        "phone": "555-0291",
        "email": "james.kim54@example.org",
        "address": "1304 Willow Way",
        "notes": "Atrial fibrillation; apixaban 5mg BID. Cardiology consult pending.",
    },
    {
        "id": "P-024",
        "full_name": "Fatima Al-Mansoor",
        "dob": "1990-09-11",
        "phone": "555-0298",
        "email": "fatima.almansoor@example.org",
        "address": "519 Redwood Ave, Unit 2",
        "notes": "Annual wellness exam normal. Prefers female provider.",
    },
    {
        "id": "P-025",
        "full_name": "Patrick Sullivan",
        "dob": "1960-04-25",
        "phone": "555-0304",
        "email": "psullivan60@example.org",
        "address": "2040 Ridgecrest Rd",
        "notes": "BPH managed with tamsulosin 0.4mg. PSA stable.",
    },
    {
        "id": "P-026",
        "full_name": "Mei-Ling Zhou",
        "dob": "1974-10-18",
        "phone": "555-0311",
        "email": "mlzhou@example.org",
        "address": "388 Cypress Ln",
        "notes": "Gestational diabetes history; yearly fasting glucose screening.",
    },
    {
        "id": "P-027",
        "full_name": "Sarah Miller",
        "dob": "1958-01-17",
        "phone": "555-0318",
        "email": "s.miller58@example.org",
        "address": "621 Highland Dr",
        "notes": "Osteoarthritis right knee; physical therapy referral active.",
    },
    {
        "id": "P-028",
        "full_name": "Daniel Mensah",
        "dob": "1983-07-03",
        "phone": "555-0325",
        "email": "d.mensah@example.org",
        "address": "1177 Brookside Ave",
        "notes": "Sleep apnea; CPAP adherence >90%.",
    },
    {
        "id": "P-029",
        "full_name": "Claire Beaumont",
        "dob": "1997-05-09",
        "phone": "555-0332",
        "email": "claire.beaumont@example.org",
        "address": "403 Orchard St, Apt 6",
        "notes": "Eczema mild; hydrocortisone 1% cream PRN.",
    },
    {
        "id": "P-030",
        "full_name": "Walter Zimmerman",
        "dob": "1946-11-05",
        "phone": "555-0340",
        "email": "w.zimmerman@example.org",
        "address": "910 Sunset Terrace",
        "notes": "Pacemaker check every 6 months. Shingles vaccine series complete.",
    },
]

PATIENT_COLUMNS = (
    "id",
    "full_name",
    "dob",
    "phone",
    "email",
    "address",
    "notes",
    "updated_at",
)


def init_db(db_path: str) -> None:
    """Create a fresh SQLite database seeded with the 30 synthetic patients."""
    if os.path.exists(db_path):
        os.remove(db_path)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = db_path + suffix
        if os.path.exists(sidecar):
            os.remove(sidecar)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE patients (
                id TEXT PRIMARY KEY,
                full_name TEXT NOT NULL,
                dob TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT NOT NULL,
                address TEXT NOT NULL,
                notes TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO patients (id, full_name, dob, phone, email, address, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    p["id"],
                    p["full_name"],
                    p["dob"],
                    p["phone"],
                    p["email"],
                    p["address"],
                    p["notes"],
                    DEFAULT_SEED_TS,
                )
                for p in SEED_PATIENTS
            ],
        )
        conn.commit()
    finally:
        conn.close()


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Oakridge Community Clinic — Patient Intake & Records</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; background: #f4f6f8; color: #1f2933; }
  header { background: #1e4d5c; color: #fff; padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; }
  header h1 { margin: 0; font-size: 18px; }
  .toolbar { background: #fff; border-bottom: 1px solid #d9e2ec; padding: 12px 24px; display: flex; gap: 10px; align-items: center; }
  .toolbar input { padding: 7px 10px; width: 280px; border: 1px solid #bcccdc; border-radius: 4px; }
  .toolbar button, .btn { padding: 7px 12px; border: 1px solid #1e4d5c; background: #1e4d5c; color: #fff; border-radius: 4px; cursor: pointer; font-size: 13px; }
  .btn-secondary { background: #fff; color: #1e4d5c; }
  .layout { display: grid; grid-template-columns: 1.5fr 1fr; gap: 20px; padding: 20px 24px; }
  .card { background: #fff; border: 1px solid #d9e2ec; border-radius: 6px; padding: 16px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { border-bottom: 1px solid #e4e7eb; padding: 8px 6px; text-align: left; }
  th { background: #f8fafc; font-weight: 600; }
  .pager { margin-top: 12px; display: flex; justify-content: space-between; align-items: center; font-size: 13px; }
  label { display: block; font-size: 12px; font-weight: 600; margin-top: 10px; margin-bottom: 3px; color: #334e68; }
  .form-input, textarea { width: 100%; box-sizing: border-box; padding: 7px 8px; border: 1px solid #bcccdc; border-radius: 4px; font-size: 13px; font-family: inherit; }
  textarea { min-height: 76px; resize: vertical; }
  .form-actions { margin-top: 14px; display: flex; gap: 10px; align-items: center; }
  #last-saved { margin: 12px 24px 0; padding: 12px 16px; background: #e3f9e5; border: 1px solid #7bc47f; border-radius: 6px; font-size: 13px; display: none; }
  #form-error { margin-top: 10px; padding: 8px 10px; background: #ffe3e3; border: 1px solid #ef4e4e; border-radius: 4px; color: #8a041a; font-size: 12px; display: none; }
  .meta { font-size: 12px; color: #627d98; }
</style>
</head>
<body>
<header>
  <h1>Oakridge Community Clinic — Patient Intake &amp; Records</h1>
  <span class="meta" style="color:#d9e2ec;">Front Desk Portal</span>
</header>

<div id="last-saved" role="status" aria-live="polite"></div>

<div class="toolbar">
  <input id="search-input" type="text" placeholder="Search by name, DOB, phone, ID, or address..." />
  <button id="btn-search" type="button">Search</button>
  <button id="btn-clear-search" type="button" class="btn-secondary">Clear</button>
  <span style="flex:1;"></span>
  <button id="btn-new-patient" type="button">+ New Patient</button>
</div>

<div class="layout">
  <div class="card">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
      <strong>Patient Directory</strong>
      <span id="page-meta" class="meta">Page 1 of 1</span>
    </div>
    <table id="patient-table">
      <thead>
        <tr>
          <th>ID</th>
          <th>Full Name</th>
          <th>DOB</th>
          <th>Phone</th>
          <th>Address</th>
          <th>Action</th>
        </tr>
      </thead>
      <tbody id="patient-tbody"></tbody>
    </table>
    <div class="pager">
      <button id="btn-prev" type="button" class="btn btn-secondary">Previous</button>
      <span id="pager-info">Showing 0-0 of 0</span>
      <button id="btn-next" type="button" class="btn btn-secondary">Next</button>
    </div>
  </div>

  <div class="card">
    <h2 id="form-heading" style="margin:0 0 10px; font-size:16px;">Add New Patient</h2>
    <form id="patient-form" onsubmit="return false;">
      <label for="f-full-name">Full Name</label>
      <input id="f-full-name" class="form-input" type="text" />

      <label for="f-dob">Date of Birth (YYYY-MM-DD)</label>
      <input id="f-dob" class="form-input" type="text" placeholder="YYYY-MM-DD" />

      <label for="f-phone">Phone</label>
      <input id="f-phone" class="form-input" type="text" placeholder="555-0100" />

      <label for="f-email">Email</label>
      <input id="f-email" class="form-input" type="text" placeholder="name@example.org" />

      <label for="f-address">Address</label>
      <input id="f-address" class="form-input" type="text" />

      <label for="f-notes">Clinical Notes</label>
      <textarea id="f-notes"></textarea>

      <div id="form-error"></div>

      <div class="form-actions">
        <button id="btn-save" type="button" class="btn">Save New Patient</button>
        <button id="btn-reset-form" type="button" class="btn btn-secondary">Clear Form</button>
      </div>
    </form>
  </div>
</div>

<script>
let currentPage = 1;
let totalPages = 1;
let currentQuery = "";
let editPatientId = null;

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function setAddMode() {
  editPatientId = null;
  document.getElementById("form-heading").textContent = "Add New Patient";
  document.getElementById("btn-save").textContent = "Save New Patient";
  document.getElementById("f-full-name").value = "";
  document.getElementById("f-dob").value = "";
  document.getElementById("f-phone").value = "";
  document.getElementById("f-email").value = "";
  document.getElementById("f-address").value = "";
  document.getElementById("f-notes").value = "";
  hideError();
}

function setEditMode(p) {
  editPatientId = p.id;
  document.getElementById("form-heading").textContent = "Edit Patient " + p.id;
  document.getElementById("btn-save").textContent = "Save Changes";
  document.getElementById("f-full-name").value = p.full_name || "";
  document.getElementById("f-dob").value = p.dob || "";
  document.getElementById("f-phone").value = p.phone || "";
  document.getElementById("f-email").value = p.email || "";
  document.getElementById("f-address").value = p.address || "";
  document.getElementById("f-notes").value = p.notes || "";
  hideError();
}

function showError(msg) {
  const el = document.getElementById("form-error");
  el.textContent = msg;
  el.style.display = "block";
}

function hideError() {
  const el = document.getElementById("form-error");
  el.textContent = "";
  el.style.display = "none";
}

function showSavedCard(actionLabel, p) {
  const el = document.getElementById("last-saved");
  el.innerHTML = "<strong>" + esc(actionLabel) + " " + esc(p.id) + ":</strong> "
    + esc(p.full_name) + " | DOB: " + esc(p.dob)
    + " | Phone: " + esc(p.phone) + " | Email: " + esc(p.email)
    + " | Address: " + esc(p.address);
  el.style.display = "block";
}

async function loadPatients() {
  const params = new URLSearchParams({ page: String(currentPage), q: currentQuery });
  const resp = await fetch("/api/patients?" + params.toString());
  const data = await resp.json();
  currentPage = data.page;
  totalPages = data.total_pages;

  document.getElementById("page-meta").textContent = "Page " + data.page + " of " + data.total_pages
    + (currentQuery ? " (filtered: '" + currentQuery + "')" : "");
  const start = data.total_filtered === 0 ? 0 : (data.page - 1) * data.page_size + 1;
  const end = Math.min(data.page * data.page_size, data.total_filtered);
  document.getElementById("pager-info").textContent = "Showing " + start + "-" + end + " of " + data.total_filtered;

  document.getElementById("btn-prev").disabled = data.page <= 1;
  document.getElementById("btn-next").disabled = data.page >= data.total_pages;

  const tbody = document.getElementById("patient-tbody");
  tbody.innerHTML = "";
  for (const p of data.patients) {
    const tr = document.createElement("tr");
    tr.dataset.patientId = p.id;
    tr.innerHTML = "<td>" + esc(p.id) + "</td>"
      + "<td>" + esc(p.full_name) + "</td>"
      + "<td>" + esc(p.dob) + "</td>"
      + "<td>" + esc(p.phone) + "</td>"
      + "<td>" + esc(p.address) + "</td>"
      + '<td><button type="button" class="btn btn-secondary btn-edit" data-id="' + esc(p.id) + '">Edit</button></td>';
    tbody.appendChild(tr);
  }
  for (const btn of tbody.querySelectorAll(".btn-edit")) {
    btn.addEventListener("click", async () => {
      const pid = btn.getAttribute("data-id");
      const r = await fetch("/api/patients/" + encodeURIComponent(pid));
      if (r.ok) {
        const p = await r.json();
        setEditMode(p);
      }
    });
  }
}

async function handleSave() {
  hideError();
  const payload = {
    full_name: document.getElementById("f-full-name").value.trim(),
    dob: document.getElementById("f-dob").value.trim(),
    phone: document.getElementById("f-phone").value.trim(),
    email: document.getElementById("f-email").value.trim(),
    address: document.getElementById("f-address").value.trim(),
    notes: document.getElementById("f-notes").value,
  };
  if (!payload.full_name || !payload.dob) {
    showError("Full Name and Date of Birth are required.");
    return;
  }
  const targetId = editPatientId;
  const url = targetId ? ("/api/patients/" + encodeURIComponent(targetId)) : "/api/patients";
  const method = targetId ? "PUT" : "POST";
  const resp = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) {
    showError(data.error || "Save failed.");
    return;
  }
  showSavedCard(targetId ? "Updated Patient" : "Saved New Patient", data);
  if (!targetId) {
    setAddMode();
  } else {
    setEditMode(data);
  }
  await loadPatients();
}

document.getElementById("btn-save").addEventListener("click", handleSave);
document.getElementById("btn-new-patient").addEventListener("click", setAddMode);
document.getElementById("btn-reset-form").addEventListener("click", setAddMode);
document.getElementById("btn-search").addEventListener("click", () => {
  currentQuery = document.getElementById("search-input").value.trim();
  currentPage = 1;
  loadPatients();
});
document.getElementById("search-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    currentQuery = document.getElementById("search-input").value.trim();
    currentPage = 1;
    loadPatients();
  }
});
document.getElementById("btn-clear-search").addEventListener("click", () => {
  document.getElementById("search-input").value = "";
  currentQuery = "";
  currentPage = 1;
  loadPatients();
});
document.getElementById("btn-prev").addEventListener("click", () => {
  if (currentPage > 1) { currentPage -= 1; loadPatients(); }
});
document.getElementById("btn-next").addEventListener("click", () => {
  if (currentPage < totalPages) { currentPage += 1; loadPatients(); }
});

loadPatients();
</script>
</body>
</html>
"""


def make_handler(db_path: str, slow_save_ms: int) -> type[BaseHTTPRequestHandler]:
    class ClinicHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, code: int, content_type: str, raw: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(body.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/":
                self._send_bytes(200, "text/html; charset=utf-8", INDEX_HTML.encode("utf-8"))
                return

            if path == "/health":
                self._send_json(200, {"status": "ok"})
                return

            if path == "/export.csv":
                conn = _connect(db_path)
                try:
                    rows = conn.execute(
                        "SELECT id, full_name, dob, phone, email, address, notes, updated_at "
                        "FROM patients ORDER BY id ASC"
                    ).fetchall()
                finally:
                    conn.close()
                buf = io.StringIO()
                writer = csv.writer(buf, lineterminator="\n")
                writer.writerow(PATIENT_COLUMNS)
                for r in rows:
                    writer.writerow([r[col] for col in PATIENT_COLUMNS])
                self._send_bytes(200, "text/csv; charset=utf-8", buf.getvalue().encode("utf-8"))
                return

            if path == "/api/patients":
                qs = parse_qs(parsed.query)
                try:
                    page = max(1, int(qs.get("page", ["1"])[0]))
                except ValueError:
                    page = 1
                q = qs.get("q", [""])[0].strip()
                page_size = 10

                conn = _connect(db_path)
                try:
                    total_all = conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
                    if q:
                        like = f"%{q}%"
                        where = (
                            "WHERE id LIKE ? OR full_name LIKE ? OR dob LIKE ? "
                            "OR phone LIKE ? OR email LIKE ? OR address LIKE ?"
                        )
                        params = (like, like, like, like, like, like)
                    else:
                        where = ""
                        params = ()
                    total_filtered = conn.execute(
                        f"SELECT COUNT(*) FROM patients {where}", params
                    ).fetchone()[0]
                    total_pages = max(1, (total_filtered + page_size - 1) // page_size)
                    if page > total_pages:
                        page = total_pages
                    offset = (page - 1) * page_size
                    rows = conn.execute(
                        f"SELECT id, full_name, dob, phone, email, address, notes, updated_at "
                        f"FROM patients {where} ORDER BY id ASC LIMIT ? OFFSET ?",
                        (*params, page_size, offset),
                    ).fetchall()
                finally:
                    conn.close()

                self._send_json(
                    200,
                    {
                        "page": page,
                        "page_size": page_size,
                        "total_all": total_all,
                        "total_filtered": total_filtered,
                        "total_pages": total_pages,
                        "patients": [dict(r) for r in rows],
                    },
                )
                return

            if path.startswith("/api/patients/"):
                pid = path[len("/api/patients/") :]
                conn = _connect(db_path)
                try:
                    row = conn.execute(
                        "SELECT id, full_name, dob, phone, email, address, notes, updated_at "
                        "FROM patients WHERE id = ?",
                        (pid,),
                    ).fetchone()
                finally:
                    conn.close()
                if not row:
                    self._send_json(404, {"error": f"Patient {pid} not found"})
                    return
                self._send_json(200, dict(row))
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/api/patients":
                self._send_json(404, {"error": "Not found"})
                return
            try:
                data = self._read_json()
            except Exception as exc:
                self._send_json(400, {"error": f"Invalid JSON: {exc}"})
                return

            full_name = str(data.get("full_name", "")).strip()
            dob = str(data.get("dob", "")).strip()
            if not full_name or not dob:
                self._send_json(400, {"error": "full_name and dob are required"})
                return

            # Ordinary legacy small-clinic EHR save latency (genuinely commits cleanly)
            if slow_save_ms > 0:
                time.sleep(slow_save_ms / 1000.0)

            now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn = _connect(db_path)
            try:
                conn.isolation_level = None
                conn.execute("BEGIN IMMEDIATE")
                max_num = conn.execute(
                    "SELECT COALESCE(MAX(CAST(SUBSTR(id, 3) AS INTEGER)), 0) FROM patients"
                ).fetchone()[0]
                new_id = f"P-{max_num + 1:03d}"
                record = {
                    "id": new_id,
                    "full_name": full_name,
                    "dob": dob,
                    "phone": str(data.get("phone", "")).strip(),
                    "email": str(data.get("email", "")).strip(),
                    "address": str(data.get("address", "")).strip(),
                    "notes": str(data.get("notes", "")),
                    "updated_at": now_ts,
                }
                conn.execute(
                    """
                    INSERT INTO patients (id, full_name, dob, phone, email, address, notes, updated_at)
                    VALUES (:id, :full_name, :dob, :phone, :email, :address, :notes, :updated_at)
                    """,
                    record,
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

            self._send_json(201, record)

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/patients/"):
                self._send_json(404, {"error": "Not found"})
                return
            pid = parsed.path[len("/api/patients/") :]
            try:
                data = self._read_json()
            except Exception as exc:
                self._send_json(400, {"error": f"Invalid JSON: {exc}"})
                return

            full_name = str(data.get("full_name", "")).strip()
            dob = str(data.get("dob", "")).strip()
            if not full_name or not dob:
                self._send_json(400, {"error": "full_name and dob are required"})
                return

            now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn = _connect(db_path)
            try:
                exists = conn.execute("SELECT 1 FROM patients WHERE id = ?", (pid,)).fetchone()
                if not exists:
                    self._send_json(404, {"error": f"Patient {pid} not found"})
                    return
                record = {
                    "id": pid,
                    "full_name": full_name,
                    "dob": dob,
                    "phone": str(data.get("phone", "")).strip(),
                    "email": str(data.get("email", "")).strip(),
                    "address": str(data.get("address", "")).strip(),
                    "notes": str(data.get("notes", "")),
                    "updated_at": now_ts,
                }
                conn.execute(
                    """
                    UPDATE patients
                    SET full_name=:full_name, dob=:dob, phone=:phone,
                        email=:email, address=:address, notes=:notes, updated_at=:updated_at
                    WHERE id=:id
                    """,
                    record,
                )
                conn.commit()
            finally:
                conn.close()

            self._send_json(200, record)

    return ClinicHandler


def start_server(
    db_path: str, host: str = "127.0.0.1", port: int = 8765, slow_save_ms: int = 3500
) -> ThreadingHTTPServer:
    handler_cls = make_handler(db_path=db_path, slow_save_ms=slow_save_ms)
    server = ThreadingHTTPServer((host, port), handler_cls)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Oakridge Community Clinic local portal")
    parser.add_argument("--db", default="clinic.db", help="Path to SQLite database file")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--slow-save-ms", type=int, default=3500)
    parser.add_argument("--seed", action="store_true", help="Reset and seed DB before starting")
    args = parser.parse_args()

    if args.seed or not os.path.exists(args.db):
        init_db(args.db)

    server = start_server(args.db, host=args.host, port=args.port, slow_save_ms=args.slow_save_ms)
    print(f"Clinic portal listening on http://{args.host}:{args.port} (db={args.db}, slow_save_ms={args.slow_save_ms})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
