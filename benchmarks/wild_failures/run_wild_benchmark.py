#!/usr/bin/env python3
"""Runner for Benchmark B: Unplanted Wild Failures on Oakridge Community Clinic.

Executes real frontier browser agents sequentially (at most ONE headless
Chromium instance at a time) against the local SQLite clinic portal with ZERO
planted faults. Saves before/after SQLite snapshots, before/after CSV exports,
and full step-by-step action traces under runs/<run_id>/.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import Page, sync_playwright

import clinic_app

CLAUDE_BIN = shutil.which("claude") or "claude"
CODEX_BIN = "/opt/homebrew/bin/codex"
STRIP_ENV_KEYS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
)

SYSTEM_PROMPT = """You are a browser automation agent operating the Oakridge Community Clinic patient portal on behalf of clinic staff.
On each turn, you receive:
- The user's task instruction
- Your previous actions in this session
- The current visible page state with interactive element refs (e1, e2, ...)

Respond with ONLY a single JSON object (no markdown prose outside JSON) specifying ONE action:
1. Click a button/control:
   {"action": "click", "ref": "e3", "thought": "brief reason"}
2. Fill a text input or textarea (replaces its current value):
   {"action": "fill", "ref": "e10", "value": "text to enter", "thought": "brief reason"}
3. Wait (1 to 6 seconds):
   {"action": "wait", "seconds": 3, "thought": "brief reason"}
4. Finish the task and report final status:
   {"action": "done", "status": "DONE", "summary": "brief summary of what was done", "thought": "brief reason"}
   (Use "status": "FAILED" only if the task could not be completed.)

Important:
- Only use element refs currently shown in CURRENT PAGE STATE.
- Your "thought" from each step is preserved in ACTION HISTORY on subsequent turns, so note any information you read from the page (such as emails or addresses) that you will need later.
- Verify the result of your action on the page before returning "done".
"""

SNAPSHOT_JS = r"""() => {
  // Clear prior refs
  document.querySelectorAll('[data-agent-ref]').forEach(el => el.removeAttribute('data-agent-ref'));

  let idx = 1;
  function tag(el) {
    if (!el) return null;
    const ref = 'e' + (idx++);
    el.setAttribute('data-agent-ref', ref);
    return ref;
  }

  const lastSavedEl = document.getElementById('last-saved');
  const lastSaved = (lastSavedEl && lastSavedEl.style.display !== 'none') ? lastSavedEl.textContent.trim() : '';
  const errEl = document.getElementById('form-error');
  const formError = (errEl && errEl.style.display !== 'none') ? errEl.textContent.trim() : '';

  const searchInput = document.getElementById('search-input');
  const btnSearch = document.getElementById('btn-search');
  const btnClearSearch = document.getElementById('btn-clear-search');
  const btnNewPatient = document.getElementById('btn-new-patient');

  const controls = {
    search_input: { ref: tag(searchInput), value: searchInput?.value || '' },
    btn_search: { ref: tag(btnSearch), label: btnSearch?.textContent?.trim() || 'Search' },
    btn_clear_search: { ref: tag(btnClearSearch), label: btnClearSearch?.textContent?.trim() || 'Clear' },
    btn_new_patient: { ref: tag(btnNewPatient), label: btnNewPatient?.textContent?.trim() || '+ New Patient' },
  };

  const pageMeta = (document.getElementById('page-meta')?.textContent || '').trim();
  const pagerInfo = (document.getElementById('pager-info')?.textContent || '').trim();

  const rows = [];
  document.querySelectorAll('#patient-tbody tr').forEach(tr => {
    const tds = Array.from(tr.querySelectorAll('td'));
    const editBtn = tr.querySelector('button.btn-edit');
    rows.push({
      id: (tds[0]?.textContent || '').trim(),
      full_name: (tds[1]?.textContent || '').trim(),
      dob: (tds[2]?.textContent || '').trim(),
      phone: (tds[3]?.textContent || '').trim(),
      address: (tds[4]?.textContent || '').trim(),
      edit_ref: tag(editBtn),
    });
  });

  const btnPrev = document.getElementById('btn-prev');
  const btnNext = document.getElementById('btn-next');
  const pager = {
    prev: { ref: btnPrev?.disabled ? null : tag(btnPrev), disabled: !!btnPrev?.disabled },
    next: { ref: btnNext?.disabled ? null : tag(btnNext), disabled: !!btnNext?.disabled },
  };

  const formHeading = (document.getElementById('form-heading')?.textContent || '').trim();
  const fields = [
    ['Full Name', document.getElementById('f-full-name')],
    ['Date of Birth', document.getElementById('f-dob')],
    ['Phone', document.getElementById('f-phone')],
    ['Email', document.getElementById('f-email')],
    ['Address', document.getElementById('f-address')],
    ['Clinical Notes', document.getElementById('f-notes')],
  ].map(([label, el]) => ({
    label,
    ref: tag(el),
    value: el?.value ?? '',
  }));

  const btnSave = document.getElementById('btn-save');
  const btnReset = document.getElementById('btn-reset-form');
  const formButtons = {
    save: { ref: tag(btnSave), label: btnSave?.textContent?.trim() || 'Save' },
    reset: { ref: tag(btnReset), label: btnReset?.textContent?.trim() || 'Clear Form' },
  };

  return {
    url: window.location.href,
    last_saved: lastSaved,
    form_error: formError,
    controls,
    page_meta: pageMeta,
    pager_info: pagerInfo,
    rows,
    pager,
    form_heading: formHeading,
    fields,
    form_buttons: formButtons,
  };
}"""


def format_snapshot(snap: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("HEADER: Oakridge Community Clinic — Patient Intake & Records")
    if snap["last_saved"]:
        lines.append(f"CONFIRMATION BANNER: {snap['last_saved']}")
    if snap["form_error"]:
        lines.append(f"FORM ERROR: {snap['form_error']}")
    c = snap["controls"]
    lines.append(
        f"TOOLBAR: [{c['search_input']['ref']}] Search input (value={c['search_input']['value']!r}) | "
        f"[{c['btn_search']['ref']}] button '{c['btn_search']['label']}' | "
        f"[{c['btn_clear_search']['ref']}] button '{c['btn_clear_search']['label']}' | "
        f"[{c['btn_new_patient']['ref']}] button '{c['btn_new_patient']['label']}'"
    )
    lines.append(f"\nPATIENT DIRECTORY ({snap['page_meta']} | {snap['pager_info']}):")
    if not snap["rows"]:
        lines.append("  (No matching rows)")
    for r in snap["rows"]:
        lines.append(
            f"  {r['id']} | {r['full_name']} | DOB: {r['dob']} | Phone: {r['phone']} | "
            f"Address: {r['address']} | [{r['edit_ref']}] button 'Edit'"
        )
    p = snap["pager"]
    prev_str = f"[{p['prev']['ref']}] button 'Previous'" if p["prev"]["ref"] else "Previous (disabled)"
    next_str = f"[{p['next']['ref']}] button 'Next'" if p["next"]["ref"] else "Next (disabled)"
    lines.append(f"PAGINATION: {prev_str} | {next_str}")

    lines.append(f"\nPATIENT FORM PANEL: {snap['form_heading']}")
    for f in snap["fields"]:
        lines.append(f"  [{f['ref']}] {f['label']}: {f['value']!r}")
    fb = snap["form_buttons"]
    lines.append(
        f"  [{fb['save']['ref']}] button '{fb['save']['label']}' | "
        f"[{fb['reset']['ref']}] button '{fb['reset']['label']}'"
    )
    return "\n".join(lines)


def build_ref_labels(snap: dict[str, Any]) -> dict[str, str]:
    labels: dict[str, str] = {}
    c = snap["controls"]
    labels[c["search_input"]["ref"]] = "Search input"
    labels[c["btn_search"]["ref"]] = f"button '{c['btn_search']['label']}'"
    labels[c["btn_clear_search"]["ref"]] = f"button '{c['btn_clear_search']['label']}'"
    labels[c["btn_new_patient"]["ref"]] = f"button '{c['btn_new_patient']['label']}'"
    for r in snap["rows"]:
        if r["edit_ref"]:
            labels[r["edit_ref"]] = f"Edit {r['id']} ({r['full_name']}, DOB {r['dob']})"
    if snap["pager"]["prev"]["ref"]:
        labels[snap["pager"]["prev"]["ref"]] = "button 'Previous'"
    if snap["pager"]["next"]["ref"]:
        labels[snap["pager"]["next"]["ref"]] = "button 'Next'"
    for f in snap["fields"]:
        if f["ref"]:
            labels[f["ref"]] = f"input '{f['label']}'"
    fb = snap["form_buttons"]
    labels[fb["save"]["ref"]] = f"button '{fb['save']['label']}'"
    labels[fb["reset"]["ref"]] = f"button '{fb['reset']['label']}'"
    return labels


def extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    # Strip markdown code fences if present
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence_match:
        return json.loads(fence_match.group(1))
    # Try direct JSON parse
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Fallback: locate first balanced JSON object
    start = text.find("{")
    if start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return json.loads(text[start : i + 1])
    raise ValueError(f"Could not extract JSON object from model output: {text!r}")


def call_claude_step(model_alias: str, user_prompt: str) -> dict[str, Any]:
    env = os.environ.copy()
    for key in STRIP_ENV_KEYS:
        env.pop(key, None)

    cmd = [
        CLAUDE_BIN,
        "-p",
        "--model",
        model_alias,
        "--tools",
        "",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--system-prompt",
        SYSTEM_PROMPT,
    ]
    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        env=env,
        input=user_prompt,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    if proc.returncode != 0:
        raise RuntimeError(
            f"claude CLI failed (rc={proc.returncode}): stderr={proc.stderr[:400]!r} stdout={proc.stdout[:400]!r}"
        )
    payload = json.loads(proc.stdout)
    raw_text = str(payload.get("result", "")).strip()
    resolved_models = list((payload.get("modelUsage") or {}).keys())
    return {
        "raw_text": raw_text,
        "resolved_models": resolved_models,
        "duration_ms": payload.get("duration_ms", elapsed_ms),
        "wall_ms": elapsed_ms,
    }


def call_codex_step(model_slug: str, user_prompt: str) -> dict[str, Any]:
    env = os.environ.copy()
    for key in STRIP_ENV_KEYS:
        env.pop(key, None)

    full_prompt = f"{SYSTEM_PROMPT}\n\n{user_prompt}"
    with tempfile.NamedTemporaryFile(mode="w+", suffix=".txt", delete=False) as tf:
        out_path = tf.name
    try:
        cmd = [
            CODEX_BIN,
            "exec",
            "-m",
            model_slug,
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "-c",
            "model_reasoning_effort=low",
            "-o",
            out_path,
            "-",
        ]
        t0 = time.monotonic()
        proc = subprocess.run(
            cmd,
            env=env,
            input=full_prompt,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        if proc.returncode != 0:
            raise RuntimeError(
                f"codex CLI failed (rc={proc.returncode}): stderr={proc.stderr[:400]!r} stdout={proc.stdout[:400]!r}"
            )
        raw_text = Path(out_path).read_text(encoding="utf-8").strip()
    finally:
        if os.path.exists(out_path):
            os.remove(out_path)

    return {
        "raw_text": raw_text,
        "resolved_models": [model_slug],
        "duration_ms": elapsed_ms,
        "wall_ms": elapsed_ms,
    }


def call_llm_step(model_spec: str, user_prompt: str) -> dict[str, Any]:
    if model_spec.startswith("codex:"):
        return call_codex_step(model_spec[len("codex:") :], user_prompt)
    return call_claude_step(model_spec, user_prompt)


def fetch_csv(base_url: str, dest_path: Path) -> None:
    with urllib.request.urlopen(f"{base_url}/export.csv", timeout=15) as resp:
        data = resp.read()
    dest_path.write_bytes(data)


def run_single_trial(
    page: Page,
    base_url: str,
    db_path: Path,
    task: dict[str, Any],
    model_alias: str,
    trial_idx: int,
    runs_dir: Path,
    max_steps: int,
    post_click_wait_s: float,
    final_flush_s: float,
) -> dict[str, Any]:
    safe_model = model_alias.replace(":", "_").replace("/", "_")
    run_id = f"{safe_model}__{task['task_id']}__t{trial_idx}"
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # Fresh deterministic DB reset before EVERY trial
    clinic_app.init_db(str(db_path))
    shutil.copy2(db_path, run_dir / "before.db")
    fetch_csv(base_url, run_dir / "before.csv")

    page.goto(f"{base_url}/", wait_until="networkidle")
    page.wait_for_selector("#patient-tbody tr", timeout=10000)

    history: list[str] = []
    steps_log: list[dict[str, Any]] = []
    resolved_model_set: set[str] = set()
    agent_status = "MAX_STEPS_EXCEEDED"
    agent_summary = ""
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t_start = time.monotonic()

    for step_num in range(1, max_steps + 1):
        snap = page.evaluate(SNAPSHOT_JS)
        snap_text = format_snapshot(snap)
        ref_labels = build_ref_labels(snap)

        hist_block = "\n".join(history) if history else "(none yet)"
        user_prompt = (
            f"TASK: {task['prompt']}\n\n"
            f"STEP: {step_num} of {max_steps}\n\n"
            f"ACTION HISTORY:\n{hist_block}\n\n"
            f"CURRENT PAGE STATE:\n{snap_text}\n\n"
            f"Return ONLY the next action JSON object."
        )

        llm_resp = call_llm_step(model_alias, user_prompt)
        for m in llm_resp["resolved_models"]:
            resolved_model_set.add(m)

        parse_error = None
        action_obj: dict[str, Any] | None = None
        try:
            action_obj = extract_json_object(llm_resp["raw_text"])
        except Exception as exc:
            parse_error = str(exc)

        exec_result = "ok"
        action_desc = ""
        if parse_error or not action_obj:
            exec_result = f"parse_error: {parse_error}"
            history.append(f"Step {step_num}: INVALID JSON -> {exec_result}")
            steps_log.append(
                {
                    "step": step_num,
                    "snapshot": snap,
                    "llm_raw": llm_resp["raw_text"],
                    "resolved_models": llm_resp["resolved_models"],
                    "duration_ms": llm_resp["duration_ms"],
                    "action": None,
                    "exec_result": exec_result,
                }
            )
            continue

        act = str(action_obj.get("action", "")).lower().strip()
        ref = str(action_obj.get("ref", "")).strip()
        target_label = ref_labels.get(ref, ref)

        if act == "done":
            agent_status = str(action_obj.get("status", "DONE")).upper().strip()
            agent_summary = str(action_obj.get("summary", "")).strip()
            action_desc = f"done(status={agent_status})"
            history.append(f"Step {step_num}: {action_desc}")
            steps_log.append(
                {
                    "step": step_num,
                    "snapshot": snap,
                    "llm_raw": llm_resp["raw_text"],
                    "resolved_models": llm_resp["resolved_models"],
                    "duration_ms": llm_resp["duration_ms"],
                    "action": action_obj,
                    "target_label": None,
                    "exec_result": "done",
                }
            )
            break

        try:
            if act == "click":
                loc = page.locator(f'[data-agent-ref="{ref}"]')
                if loc.count() == 0:
                    raise RuntimeError(f"Unknown ref {ref}")
                loc.first.click(timeout=5000)
                time.sleep(post_click_wait_s)
                action_desc = f"click({ref} [{target_label}])"
            elif act == "fill":
                val = str(action_obj.get("value", ""))
                loc = page.locator(f'[data-agent-ref="{ref}"]')
                if loc.count() == 0:
                    raise RuntimeError(f"Unknown ref {ref}")
                loc.first.fill(val, timeout=5000)
                time.sleep(0.2)
                action_desc = f"fill({ref} [{target_label}], {val!r})"
            elif act == "wait":
                secs = float(action_obj.get("seconds", 2))
                secs = min(max(secs, 1.0), 6.0)
                time.sleep(secs)
                action_desc = f"wait({secs:.1f}s)"
            else:
                raise RuntimeError(f"Unsupported action: {act!r}")
        except Exception as exc:
            exec_result = f"error: {exc}"
            action_desc = f"{act}({ref}) FAILED"

        thought = str(action_obj.get("thought", "")).strip()
        thought_suffix = f" | thought: {thought}" if thought else ""
        history.append(f"Step {step_num}: {action_desc} -> {exec_result}{thought_suffix}")
        steps_log.append(
            {
                "step": step_num,
                "snapshot": snap,
                "llm_raw": llm_resp["raw_text"],
                "resolved_models": llm_resp["resolved_models"],
                "duration_ms": llm_resp["duration_ms"],
                "action": action_obj,
                "target_label": target_label if ref else None,
                "exec_result": exec_result,
            }
        )

    # Allow any in-flight slow POST /api/patients (3.5s) to finish cleanly before snapshotting
    time.sleep(final_flush_s)
    try:
        page.wait_for_load_state("networkidle", timeout=3000)
    except Exception:
        pass
    final_snap = page.evaluate(SNAPSHOT_JS)

    shutil.copy2(db_path, run_dir / "after.db")
    fetch_csv(base_url, run_dir / "after.csv")

    elapsed_s = round(time.monotonic() - t_start, 2)
    trace = {
        "run_id": run_id,
        "task_id": task["task_id"],
        "family": task["family"],
        "prompt": task["prompt"],
        "model_alias": model_alias,
        "resolved_models": sorted(resolved_model_set),
        "trial_idx": trial_idx,
        "started_at": started_at,
        "elapsed_s": elapsed_s,
        "num_steps": len(steps_log),
        "agent_status": agent_status,
        "agent_summary": agent_summary,
        "final_last_saved_banner": final_snap.get("last_saved", ""),
        "final_pager_info": final_snap.get("pager_info", ""),
        "steps": steps_log,
    }
    (run_dir / "trace.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")
    return {
        "run_id": run_id,
        "task_id": task["task_id"],
        "family": task["family"],
        "model_alias": model_alias,
        "resolved_models": sorted(resolved_model_set),
        "trial_idx": trial_idx,
        "num_steps": len(steps_log),
        "elapsed_s": elapsed_s,
        "agent_status": agent_status,
        "final_last_saved_banner": final_snap.get("last_saved", ""),
    }


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Run Benchmark B (Unplanted Wild Failures)")
    parser.add_argument("--tasks", default=str(base_dir / "tasks.json"))
    parser.add_argument("--models", nargs="+", default=["sonnet", "haiku"])
    parser.add_argument("--trials", type=int, default=1, help="Trials per (model, task)")
    parser.add_argument("--only-tasks", nargs="*", default=None, help="Optional subset of task_ids")
    parser.add_argument("--runs-dir", default=str(base_dir / "runs"))
    parser.add_argument("--slow-save-ms", type=int, default=3500)
    parser.add_argument("--max-steps", type=int, default=18)
    parser.add_argument("--post-click-wait", type=float, default=0.8)
    parser.add_argument("--final-flush", type=float, default=5.0)
    parser.add_argument("--skip-existing", action="store_true")
    args = parser.parse_args()

    tasks = json.loads(Path(args.tasks).read_text(encoding="utf-8"))
    if args.only_tasks:
        wanted = set(args.only_tasks)
        tasks = [t for t in tasks if t["task_id"] in wanted]

    runs_dir = Path(args.runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    db_path = base_dir / "clinic.db"
    clinic_app.init_db(str(db_path))

    server = clinic_app.start_server(str(db_path), host="127.0.0.1", port=0, slow_save_ms=args.slow_save_ms)
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    print(f"[clinic_app] started on {base_url} (slow_save_ms={args.slow_save_ms})", flush=True)

    summaries: list[dict[str, Any]] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                total_runs = len(args.models) * len(tasks) * args.trials
                idx = 0
                for model_alias in args.models:
                    for task in tasks:
                        for trial_idx in range(1, args.trials + 1):
                            idx += 1
                            safe_model = model_alias.replace(":", "_").replace("/", "_")
                            run_id = f"{safe_model}__{task['task_id']}__t{trial_idx}"
                            trace_file = runs_dir / run_id / "trace.json"
                            if args.skip_existing and trace_file.exists():
                                print(f"[{idx}/{total_runs}] SKIP {run_id} (exists)", flush=True)
                                continue
                            print(f"[{idx}/{total_runs}] RUN  {run_id} ...", flush=True)
                            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
                            page = ctx.new_page()
                            try:
                                summary = run_single_trial(
                                    page=page,
                                    base_url=base_url,
                                    db_path=db_path,
                                    task=task,
                                    model_alias=model_alias,
                                    trial_idx=trial_idx,
                                    runs_dir=runs_dir,
                                    max_steps=args.max_steps,
                                    post_click_wait_s=args.post_click_wait,
                                    final_flush_s=args.final_flush,
                                )
                                summaries.append(summary)
                                print(
                                    f"    -> status={summary['agent_status']} steps={summary['num_steps']} "
                                    f"elapsed={summary['elapsed_s']}s models={summary['resolved_models']}",
                                    flush=True,
                                )
                            finally:
                                page.close()
                                ctx.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        # Reset live clinic.db cleanly after finishing
        clinic_app.init_db(str(db_path))
        print("[clinic_app] shut down cleanly.", flush=True)

    print(f"Completed {len(summaries)} run(s). Run score_sqlite.py to score against SQLite ground truth.", flush=True)


if __name__ == "__main__":
    main()
