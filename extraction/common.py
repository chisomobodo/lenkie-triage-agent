"""Shared helpers for the document readers (no reader imports from another reader any more)."""
import re
from datetime import date
from pathlib import Path
from pydantic import BaseModel, ValidationError

from llm_common import call_tool, save_attempt


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def tokens(s):
    """Words and numbers in lower case; leading zeros are ignored so '05 Jun' and '5 Jun' compare equal."""
    return {(t.lstrip("0") or "0") if t.isdigit() else t for t in re.findall(r"[a-z0-9]+", (s or "").lower())}


def page_texts(pdf_path: Path):
    """Text of each page, or None if pypdf is not installed. Scanned pages come back empty (no text layer)."""
    try:
        from pypdf import PdfReader
        return [(pg.extract_text() or "") for pg in PdfReader(str(pdf_path)).pages]
    except ImportError:
        return None


def pdate(s):
    return date.fromisoformat(s) if s else None


def date_in_quote(d: date, quote) -> bool:
    """The ISO date must be the date printed in the quote (day, month name or abbreviation, year)."""
    t = tokens(quote)
    return str(d.day) in t and (d.strftime("%B").lower() in t or d.strftime("%b").lower() in t) and str(d.year) in t


class Cited(BaseModel):
    text: str | None = None
    value: float | None = None
    document: str | None = None   # added by Python, never by the model
    page: int | None = None
    quote: str | None = None


def grounded(items, pdf_path: Path):
    """Digital PDFs: the quote's words, the transcribed text's words and any number must all be on the cited page.
    items = [(label, page, quote, text, number)]. Returns (problems, confirmed, not_checkable); scans are not checkable."""
    texts, probs, ok, skip = page_texts(pdf_path), [], 0, 0
    for label, page, quote, text, num in items:
        if texts is None:
            skip += 1
        elif page is None or not (1 <= page <= len(texts)):
            probs.append(f"{label}: cited page {page} does not exist")
        elif not texts[page - 1].strip():
            skip += 1
        else:
            pg = tokens(texts[page - 1])
            miss = (tokens(quote) | (tokens(text) if label not in ("incorporation_date", "application_date") else set())) - pg
            if miss:
                probs.append(f"{label}: words not on cited page {page}: {sorted(miss)[:3]}")
            elif num is not None and f"{int(num):,}" not in texts[page - 1]:
                probs.append(f"{label}: number {num:,.0f} not on cited page {page}")
            else:
                ok += 1
    return probs, ok, skip


def add_document(raw: dict, doc: str):
    """Python records which file each cited item came from."""
    for v in raw.values():
        if isinstance(v, dict):
            v["document"] = doc
        elif isinstance(v, list):
            for it in v:
                if isinstance(it, dict):
                    it["document"] = doc


def extract_with_model(path: Path, pack_id: str, kind: str, tool, prompt, Model, checks, items,
                       max_tokens=3000, max_attempts=2) -> dict:
    """One model call per attempt; validate; retry once with a generic hint (no numbers are given back)."""
    extra, probs, usage = "", [], {}
    for n in range(1, max_attempts + 1):
        raw, usage = call_tool(path, tool, prompt, extra, max_tokens=max_tokens)
        add_document(raw, f"{pack_id}/{path.name}")
        save_attempt(f"{pack_id}_{kind}_attempt{n}", raw, usage)
        if raw.get("_no_tool_call"):
            probs, extra = ["model did not call the tool"], f"\nYou must answer by calling {tool['name']}."
            continue
        if not raw.get("readable", False):
            return {"status": "unreadable", "reason": raw.get("unreadable_reason", ""), "usage": usage}
        try:
            obj = Model(**raw)
        except (ValidationError, ValueError) as e:
            probs, extra = [f"schema error: {e}"], "\nCheck the output format and dates (YYYY-MM-DD)."
            continue
        gp, ok, skip = grounded(items(obj), path)
        probs = checks(obj) + gp
        if not probs:
            return {"status": "ok", "obj": obj, "confirmed": ok, "not_checkable": skip, "usage": usage, "attempts": n}
        extra = "\nA previous attempt failed consistency checks. Re-read the document and copy only what is printed."
    return {"status": "inconsistent", "problems": probs, "usage": usage}