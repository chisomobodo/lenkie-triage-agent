"""the two model steps that come AFTER extraction. The model reads and writes; Python checks and decides.
  1. sector check: reads only the business description (names removed), twice; Python combines the answers.
  2. review: writes the 30-second summary and extra red flags from numbered facts; Python checks every figure.
Answers are saved to outputs/ like the readers (<pack>_sector_1.json, <pack>_sector_2.json, <pack>_review_1.json).
Replay (default) uses saved answers and never calls the API; live (--live) calls the API only for answers not yet saved."""
import hashlib, json
from pathlib import Path

from common import tokens
from facts import SectorFact, sector_text
from figures import numbers_in, numbers_ok, words_ok, scrub, names_in, review_input, template_summary, unbracket
from models import Summary, RedFlag
from policy import Policy


class NeedsLive(Exception):
    pass


class Steps:
    """Saved model answers. get() returns a saved answer, or (live mode only) calls the model and saves it."""
    def __init__(self, out_dir="outputs", live=False):
        self.out, self.live, self.tokens_in, self.tokens_out, self.calls = Path(out_dir), live, 0, 0, 0
        self.unverified = []          # saved answers from before inputs were recorded: reused, but their input cannot be checked

    def get(self, name, call, key=None):
        """key = a hash of everything the model was given (input text, prompt, file). A saved answer whose recorded key differs is STALE:
        replay refuses it (NeedsLive) and live mode asks the model again. Saved answers with no recorded key are reused and listed in .unverified."""
        p = self.out / f"{name}.json"
        if p.exists():
            d = json.load(open(p))
            if key is None or d.get("key") is None:
                if key is not None: self.unverified.append(name)
                return d["raw"], d.get("usage", {}), "saved"
            if d["key"] == key:
                return d["raw"], d.get("usage", {}), "saved"
            if not self.live:
                raise NeedsLive(f"{name} (saved answer is stale: its input has changed)")
        elif not self.live:
            raise NeedsLive(name)
        raw, usage = call()
        self.out.mkdir(exist_ok=True)
        json.dump({"raw": raw, "usage": usage, **({"key": key} if key else {})}, open(p, "w"), indent=1)
        self.calls += 1
        self.tokens_in += usage.get("input_tokens", 0); self.tokens_out += usage.get("output_tokens", 0)
        return raw, usage, "live"


def input_key(*parts) -> str:
    return hashlib.sha256("\x1f".join(str(x) for x in parts).encode()).hexdigest()[:16]


def _call_text(tool, prompt, text, max_tokens=800):
    from llm_common import call_tool_content        # imported here so replay works without the API package
    return call_tool_content(tool, prompt, text=text, max_tokens=max_tokens)


# ------------------------------------------------------------------ 1. sector check
SECTOR_TOOL = {"name": "submit_sector", "description": "Say whether the business itself operates in an excluded sector.",
               "input_schema": {"type": "object", "required": ["status"], "properties": {
                   "status": {"type": "string", "enum": ["yes", "no", "unclear"]},
                   "sector": {"type": ["string", "null"], "description": "the excluded sector, only if status is yes"},
                   "quote": {"type": ["string", "null"], "description": "the words of the description you relied on, copied exactly"},
                   "reason": {"type": "string", "description": "a few words"}}}}


def sector_prompt(pol: Policy) -> str:
    sectors = ", ".join(pol.hard_rules.excluded_sectors)
    return (f"Below is the description of a business, taken from a loan application. The excluded sectors are: {sectors}.\n"
            "Call submit_sector.\n"
            "- yes: the business ITSELF operates in one of the excluded sectors (for example it runs a betting site). Give the sector and quote the words you relied on.\n"
            "- no: the business is not in an excluded sector. A business that only serves, advises, supplies or is otherwise related to such a sector is NOT in it.\n"
            "- unclear: the description is too vague or mixed to tell.\n"
            "If you are not sure, answer unclear. Use only the description.")


def interpret_sector(raw: dict, sent_text: str, pol: Policy):
    """Python checks one answer. Anything doubtful becomes 'unclear' (which refers, never declines). Returns (status, sector, why)."""
    if raw.get("_no_tool_call"):
        return "unclear", None, "no answer"
    st = raw.get("status")
    if st not in ("yes", "no", "unclear"):
        return "unclear", None, "invalid status"
    if st != "yes":
        return st, None, ""
    q, sector = raw.get("quote") or "", (raw.get("sector") or "").strip().lower()
    if not tokens(q) or not tokens(q) <= tokens(sent_text):
        return "unclear", None, "quote not found in the description"
    match = [s for s in pol.hard_rules.excluded_sectors if s.lower() == sector]
    if not match:
        return "unclear", None, "sector is not one of the excluded sectors"
    return "yes", match[0], ""


def combine_sector(a, b):
    """Two separate reads. A 'yes' needs both to say yes with the same sector; both 'no' is 'no'; anything else is 'unclear'."""
    (sa, xa, _), (sb, xb, _) = a, b
    if sa == "yes" and sb == "yes" and xa == xb:
        return "yes", xa
    if sa == "no" and sb == "no":
        return "no", None
    return "unclear", None


def run_sector(pack, f, pol, steps: Steps):
    """Returns (SectorFact, audit dict). If there is no description the sector stays unclear (refers)."""
    desc, desc_ev, desc_source = sector_text(f)
    if not desc:
        return SectorFact(status="unclear"), {"reason": "no business description"}
    sent = scrub(desc, names_in(f))
    answers, src = [], []
    for i in (1, 2):
        raw, _, how = steps.get(f"{pack}_sector_{i}", lambda: _call_text(SECTOR_TOOL, sector_prompt(pol), sent, 500),
                                key=input_key(sector_prompt(pol), sent))
        answers.append(interpret_sector(raw, sent, pol)); src.append(how)
    status, sector = combine_sector(*answers)
    return SectorFact(status=status, sector=sector, ev=desc_ev, source=desc_source), {"reads": [a[0] for a in answers], "why": [a[2] for a in answers], "source": src, "description_from": desc_source}


# ------------------------------------------------------------------ 2. summary and red flags
REVIEW_TOOL = {"name": "submit_review", "description": "Submit the summary and any extra red flags.",
               "input_schema": {"type": "object", "required": ["summary", "red_flags"], "properties": {
                   "summary": {"type": "string"},
                   "red_flags": {"type": "array", "items": {"type": "object", "required": ["text", "facts"], "properties": {
                       "text": {"type": "string"}, "facts": {"type": "array", "items": {"type": "integer"}}}}}}}}
REVIEW_PROMPT = """You are helping a credit analyst at a UK business lender. Below are numbered facts about one loan application [F1], [F2] ... and the outcome that
fixed rules have already decided. Call submit_review.
1. summary: at most 90 words, plain English: what the business does, the headline figures, why the rules gave this outcome, and what the analyst should look at first.
2. red_flags: up to 5 concerns that the rule results do NOT already cover (for example thin profit against revenue, borrowings large against revenue, a very young company,
   figures that look odd together). For each, list the fact numbers it relies on. If there are none, return an empty list.
Rules you must follow:
- Write every amount in full exactly as given (for example £558,000). Never round, abbreviate, calculate or invent a number; use only numbers that appear in the facts.
- Do not approve, decline or recommend anything, and do not question the outcome. A person makes the decision.
- A person makes every decision. If the outcome is Auto-decline, write that the rules flag the application for decline; never say it has been declined, closed or rejected, and never say a lead is closed.
- Names are replaced by roles such as [the company], [a director], [a company] and [an individual]. Use those words if you need to say who something is about.
- Do not give a stand-alone remark that profit is thin, low or small. Mention profit only when you compare it with another fact (for example borrowings larger than profit before tax) and say what the comparison shows.
- Do not mention that HMRC evidence was only searched for in the bank statements; the analyst already knows this.
- Do not guess any names."""


def run_review(pack, f, pol, decision, kfs, steps: Steps):
    """Returns (Summary, [RedFlag], audit). Any failed check replaces the summary with the Python template; bad flags are dropped."""
    text, ev_map = review_input(f, pol, decision, kfs)
    audit = {"input_chars": len(text)}
    fallback = Summary(text=template_summary(decision, kfs, pol), source="template", figure_check="failed_replaced_by_template")
    raw, usage, how = steps.get(f"{pack}_review_1", lambda: _call_text(REVIEW_TOOL, REVIEW_PROMPT, text, 1200),
                                key=input_key(REVIEW_PROMPT, text))
    audit.update({"source": how, "usage": usage})
    if raw.get("_no_tool_call") or not isinstance(raw.get("summary"), str):
        audit["problem"] = "model gave no usable answer"; return fallback, [], audit
    allowed, summary = numbers_in(text), raw["summary"].strip()
    probs = [f"number {n} not in the facts" for n in numbers_ok(summary, allowed)] + words_ok(summary, 110)
    if probs:
        audit["summary_problems"] = probs
        out = fallback
    else:
        out = Summary(text=unbracket(summary), source="model", figure_check="passed")
    flags, dropped = [], []
    rf = raw.get("red_flags")
    for fl in (rf if isinstance(rf, list) else [])[:5]:
        if not isinstance(fl, dict):                       # the model sometimes gives a bare string: drop it like any other bad flag, never crash
            dropped.append({"text": str(fl)[:200], "problems": ["flag was not an object with text and facts"]}); continue
        t, ids = fl.get("text"), fl.get("facts")
        t = t.strip() if isinstance(t, str) else ""
        ids = ids if isinstance(ids, list) else []
        bad = numbers_ok(t, allowed) + words_ok(t, 60) + ([] if ids and all(isinstance(i, int) and i in ev_map for i in ids) else ["cites no valid fact"])
        if not t or bad:
            dropped.append({"text": t, "problems": bad}); continue
        flags.append(RedFlag(text=unbracket(t), source="model", evidence=[e for i in ids for e in ev_map[i]]))
    audit["red_flags_dropped"] = dropped
    return out, flags, audit