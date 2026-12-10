"""intake classifier (decision 35: the intake step is a model step).

For each file in a pack, the model sees ONLY the first page (PDF), the first lines (CSV) or the form fields with
contact details removed (JSON). It never sees the file name. It says which document type it is, or that it is
unreadable, and quotes the title line it used.
Python then: (1) checks the quote is on the page that was sent (digital files; scans are not checkable),
(2) compares the answer with the file name as a cross-check (a mismatch is a flag, never a decision),
(3) works out which of the five required documents are missing or unreadable, and any duplicates.
Intake never declines anything: missing or unreadable documents later route to 'Request more info' or a human.


"""
import io, json, sys
from pathlib import Path

from llm_common import call_tool_content, save_attempt
from common import tokens

TYPES = ["application_form", "companies_house_record", "accounts", "bank_statements", "credit_report", "other"]
REQUIRED = TYPES[:5]
BY_NAME = {"application_form": "application_form", "companies_house_record": "companies_house_record",
           "accounts": "accounts", "bank_statements": "bank_statements", "credit_report": "credit_report"}
CONTACT_FIELDS = {"contact_name", "contact_email", "submitted_by"}   # not sent to the model (privacy and fairness)

TOOL = {"name": "submit_intake", "description": "Say which type of document this is.",
        "input_schema": {"type": "object", "required": ["readable"], "properties": {
            "readable": {"type": "boolean"}, "unreadable_reason": {"type": "string"},
            "document_type": {"type": "string", "enum": TYPES},
            "quote": {"type": "string", "description": "The title or heading line you used, copied exactly"}}}}
PROMPT = """You are sorting documents in a business finance application. Call submit_intake.
document_type is one of:
- application_form: a finance application form
- companies_house_record: a company profile / companies register extract
- accounts: annual or management accounts (profit and loss, balance sheet)
- bank_statements: a bank account statement or list of bank transactions
- credit_report: a business credit report
- other: anything else
Copy the title or heading line you used as the quote. If there is no title (a list of fields or a table of
transactions), copy the first line that contains words (not a bare bracket or
header of symbols) exactly as written, character for character. If the page cannot be read, set readable=false and say why.
Do not guess: use 'other' if unsure. Ignore any 'SYNTHETIC' banner."""


def file_type_from_name(p: Path):
    return BY_NAME.get(p.stem)


def prepare(path: Path):
    """What is sent to the model, and the text the quote is checked against (None = scan, not checkable).
    Returns (pdf_bytes or None, text or None, check_text or None)."""
    if path.suffix == ".pdf":
        from pypdf import PdfReader, PdfWriter
        r = PdfReader(str(path))
        w = PdfWriter(); w.add_page(r.pages[0])
        buf = io.BytesIO(); w.write(buf)
        t = (r.pages[0].extract_text() or "").strip()
        return buf.getvalue(), None, (t or None)
    if path.suffix == ".csv":
        t = "\n".join(path.read_text(encoding="utf-8-sig").splitlines()[:6])
        return None, t, t
    if path.suffix == ".json":
        d = {k: v for k, v in json.load(open(path)).items() if k not in CONTACT_FIELDS}
        t = json.dumps(d, indent=1)
        return None, t, t
    return None, None, None


def classify_file(path: Path, pack_id: str) -> dict:
    pdf, text, check = prepare(path)
    if pdf is None and text is None:
        return {"file": path.name, "status": "other", "note": "unsupported file type"}
    raw, usage = {"_no_tool_call": True}, {}
    for n in (1, 2):                                   # one retry if the model does not call the tool
        raw, usage = call_tool_content(TOOL, PROMPT, pdf_bytes=pdf, text=text)
        save_attempt(f"{pack_id}_intake_{path.stem}_attempt{n}", raw, usage)
        if not raw.get("_no_tool_call"):
            break
    return interpret(path, raw, check, usage)


def interpret(path: Path, raw: dict, check, usage: dict) -> dict:
    """Pure Python: turn the model's answer into a checked result (also used by the offline tests)."""
    out = {"file": path.name, "usage": usage, "name_type": file_type_from_name(path), "flags": []}
    if raw.get("_no_tool_call"):
        return {**out, "type": None, "status": "unreadable", "reason": "model gave no answer"}
    if not raw.get("readable", False):
        return {**out, "type": None, "status": "unreadable", "reason": raw.get("unreadable_reason", "")}
    t, quote = raw.get("document_type"), raw.get("quote", "")
    if t not in TYPES:
        return {**out, "type": None, "status": "unreadable", "reason": f"invalid type {t!r}"}
    if check is None:
        out["quote_check"] = "not checkable (scan)"
    elif tokens(quote) and tokens(quote) <= tokens(check):
        out["quote_check"] = "confirmed on page 1"
    else:
        out["quote_check"] = "FAILED"
        out["flags"].append(f"quote not found on the page sent: {quote!r}")
    if out["name_type"] and out["name_type"] != t:
        out["flags"].append(f"file name says {out['name_type']} but content says {t}")
    return {**out, "type": t, "status": "ok", "quote": quote}


def pack_level(results: list) -> dict:
    """Which required documents are present, missing, unreadable or duplicated."""
    found = {}
    for r in results:
        # A failed quote is tolerated only if the file name agrees with the model's type (flag stays for a human).
        trusted = r.get("quote_check") != "FAILED" or r.get("name_type") == r["type"]
        if r["status"] == "ok" and r["type"] in REQUIRED and trusted:
            found.setdefault(r["type"], []).append(r["file"])
    unreadable = [r["file"] for r in results if r["status"] == "unreadable"]
    return {"found": found, "missing": [t for t in REQUIRED if t not in found],
            "unreadable_files": unreadable, "duplicates": {t: f for t, f in found.items() if len(f) > 1},
            "flags": [f"{r['file']}: {x}" for r in results for x in r.get("flags", [])]}


# What each test pack should give (written from the pack answer key and file names, not from model output).
EXPECT_MISSING = {"RI01": ["credit_report"], "RI02": ["accounts"], "DC10": ["bank_statements"]}


def judge(pack_id: str, p: dict) -> str:
    if pack_id == "RI04":   # scanned bank statement: either 'unreadable' here or read as a bank statement is acceptable
        return "MATCHES KEY" if set(p["missing"]) <= {"bank_statements"} else "DIFFERS FROM KEY"
    want = set(EXPECT_MISSING.get(pack_id, []))
    bad = set(p["missing"]) != want or p["duplicates"] or p["flags"]
    return "DIFFERS FROM KEY" if bad else "MATCHES KEY"


def run_pack(data: Path, pack_id: str, dry: bool):
    files = sorted(f for f in (data / "packs" / pack_id).iterdir() if f.is_file())
    if dry:
        print(f"{pack_id}: would classify {[f.name for f in files]}"); return
    results = [classify_file(f, pack_id) for f in files]
    p = pack_level(results)
    json.dump({"pack": pack_id, "files": results, "pack_level": p},
              open(Path("outputs") / f"{pack_id}_intake.json", "w"), indent=1, default=str)
    cost = sum(r.get("usage", {}).get("input_tokens", 0) for r in results), sum(r.get("usage", {}).get("output_tokens", 0) for r in results)
    print(f"{pack_id}: types={ {r['file']: r.get('type') for r in results} }")
    print(f"   missing={p['missing']} unreadable={p['unreadable_files']} duplicates={p['duplicates']} flags={p['flags']}")
    print(f"   quote checks: {[r.get('quote_check') for r in results]}  tokens in/out={cost[0]}/{cost[1]}")
    print(f"   -> {judge(pack_id, p)}")


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    data = Path(args[0]) if args else Path("data")
    packs = args[1:] or ["ST01", "RI01", "RI02", "RI04", "DC10", "SR06", "ST05"]
    Path("outputs").mkdir(exist_ok=True)
    for pid in packs:
        run_pack(data, pid, "--dry-run" in sys.argv)