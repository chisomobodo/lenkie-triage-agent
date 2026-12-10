"""Audit log: one line added to outputs/audit_log.jsonl for EVERY run (appended, never edited), plus a copy of the full result in
outputs/results/history/. results/<pack>.json still holds the latest result for each pack; the history keeps every run.
Each line says where it came from: "upload", "test pack replay" or "test pack live run". Runs that did not end in a decision
(error, stopped at the call cap, needs live) are logged too, so the log is a complete record of what was processed."""

import json
from datetime import datetime, timezone
from pathlib import Path

LOG = "audit_log.jsonl"
SOURCES = ("upload", "test pack replay", "test pack live run")


def log_run(out_dir, source: str, pack: str, status: str, result=None, usage: dict | None = None, note: str | None = None) -> dict:
    """result: a PackResult (or None if no decision was made). Returns the line written."""
    assert source in SOURCES, source
    out = Path(out_dir)
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    entry = {"logged_at": now.isoformat(timespec="seconds"), "source": source, "pack_id": pack, "status": status,
             "company_name": None, "company_number": None, "amount_requested": None, "outcome": None, "routed_to": None, "confidence": None,
             "policy_version": None, "policy_hash": None, "model": None, "mode": None,
             "model_calls": (usage or {}).get("calls"), "tokens_in": (usage or {}).get("tokens_in"), "tokens_out": (usage or {}).get("tokens_out"),
             "result_file": None, "note": note}
    if result is not None:
        a = result.audit or {}
        entry.update(company_name=result.company_name, company_number=result.company_number, amount_requested=result.amount_requested,
                     outcome=result.outcome, routed_to=result.routed_to, confidence=result.confidence, policy_version=result.policy_version,
                     policy_hash=result.policy_hash, model=a.get("model"), mode=a.get("mode"))
        hist = out / "results" / "history"; hist.mkdir(parents=True, exist_ok=True)
        f = hist / f"{pack}_{stamp}.json"
        f.write_text(result.model_dump_json(indent=1), encoding="utf-8")
        entry["result_file"] = str(f.relative_to(out)).replace("\\", "/")
    out.mkdir(parents=True, exist_ok=True)
    with open(out / LOG, "a", encoding="utf-8") as fh:        # append only
        fh.write(json.dumps(entry) + "\n")
    return entry


def read_log(out_dir) -> list[dict]:
    p = Path(out_dir) / LOG
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass                      # a damaged line never hides the others
    return rows