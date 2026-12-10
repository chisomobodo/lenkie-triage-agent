""" plain-Python parts of the summary step. No model is used in this file.
- key_figures: revenue, profit, average bank balance, existing debt, company age, credit scores (each with evidence; missing stays missing)
- names_in / scrub: every personal or company name is removed from text before it goes to a model
- review_input: the numbered facts the model sees (no names), and the evidence behind each number
- numbers_ok / words_ok: the checks that every figure the model writes appears in its input
- template_summary: the fallback summary, built by Python only"""
import re
from facts import Facts, sector_text
from models import KeyFigure, Evidence
from policy import Policy
from rules import money, months_between, norm_name

NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
FACT_REF = re.compile(r"\[F\d+\]")


def avg_balance(f: Facts, pol: Policy):
    n = pol.hard_rules.balance_months
    keys = sorted(f.month_end_balances)[-n:]
    if len(keys) < n:
        return None, []
    return sum(f.month_end_balances[k] for k in keys) / n, [f.month_end_evidence[k] for k in keys if k in f.month_end_evidence]


def company_age(f: Facts):
    inc, app = f.incorporation_date.value, f.application_date.value
    if inc is None or app is None:
        return None
    m = months_between(inc, app)
    return f"{m // 12} years {m % 12} months ({m} months)"


def _ev(*fvs): return [x.ev for x in fvs if x.ev is not None]


def key_figures(f: Facts, pol: Policy) -> list[KeyFigure]:
    avg, avg_ev = avg_balance(f, pol)
    scores = [x for x in f.director_credit_scores if x.value is not None]
    return [
        KeyFigure(name="revenue", value=None if f.turnover_current.value is None else money(f.turnover_current.value), evidence=_ev(f.turnover_current)),
        KeyFigure(name="profit_before_tax", value=None if f.profit_before_tax.value is None else money(f.profit_before_tax.value), evidence=_ev(f.profit_before_tax)),
        KeyFigure(name="average_bank_balance", value=None if avg is None else money(avg), evidence=avg_ev),
        KeyFigure(name="existing_debt", value=None if f.total_borrowings.value is None else money(f.total_borrowings.value), evidence=f.borrowing_lines or _ev(f.total_borrowings)),
        KeyFigure(name="company_age", value=company_age(f), evidence=_ev(f.incorporation_date)),
        KeyFigure(name="company_credit_score", value=None if f.company_credit_score.value is None else f"{f.company_credit_score.value:.0f}", evidence=_ev(f.company_credit_score)),
        KeyFigure(name="director_credit_scores", value=", ".join(f"{x.value:.0f}" for x in scores) if scores else None, evidence=_ev(*scores)),
    ]


SOURCE_LABEL = {"companies_house": "Companies House record", "application": "application form", "credit_report": "credit report"}


def company_identity(f: Facts) -> dict:
    """The company's name and number for the page, taken from the documents by Python (the model never sees them).
    Companies House record first, then the application form, then the credit report. If the documents show different
    names, the note says so; nothing is picked silently. Director names are never used here."""
    order = [s for s in ("companies_house", "application", "credit_report") if s in f.names and f.names[s].value]
    out = {"company_name": None, "company_number": None, "company_name_note": None, "company_name_evidence": []}
    if order:
        first = f.names[order[0]]
        out["company_name"] = first.value
        out["company_name_evidence"] = _ev(first)
        diff = [s for s in order[1:] if norm_name(f.names[s].value) != norm_name(first.value)]
        if diff:
            out["company_name_note"] = "; ".join(f"the {SOURCE_LABEL[s]} shows '{f.names[s].value}'" for s in diff) + f" (name above is from the {SOURCE_LABEL[order[0]]})"
    for s in ("companies_house", "application", "credit_report"):
        if s in f.numbers and f.numbers[s].value:
            out["company_number"] = f.numbers[s].value
            break
    return out


def requested_amount(f: Facts) -> dict:
    """How much the business wants to borrow, for the page. From the application form, with its evidence. Missing stays None."""
    a = f.amount_requested
    return {"amount_requested": None if a.value is None else money(a.value), "amount_requested_evidence": _ev(a)}


# ------------------------------------------------------------------ names never reach a model
def names_in(f: Facts) -> list[str]:
    out = {v.value for v in f.names.values() if v.value} | {d.name for d in f.directors} | {c.debtor for c in f.ccjs} | {c.director for c in f.director_checks}
    return sorted((n for n in out if n and len(n) > 2), key=len, reverse=True)


def scrub(text: str, names: list[str]) -> str:
    for n in names:                       # longest first, so a full name is replaced before a part of it
        text = re.sub(re.escape(n), "[name removed]", text, flags=re.I)
    return text


def scrub_roles(text: str, f: Facts) -> str:
    """Names become roles, so the reader still knows WHO something is about without the name: a company name -> [the company],
    a director name -> [a director] (a judgment against a name that matches either is therefore still understood).
    A judgment debtor matching neither -> [a company] or [an individual], from the credit report's own company flag."""
    SRC = {"application": "application form", "companies_house": "Companies House record", "credit_report": "credit report"}
    from common import norm
    named = {k: v.value for k, v in f.names.items() if v.value}
    if len({norm(x) for x in named.values()}) > 1:       # the sources disagree: keep them apart so a name mismatch stays visible
        company = [(x, f"[the company as named on the {SRC.get(k, k)}]") for k, x in named.items()]
    else:
        company = [(x, "[the company]") for x in set(named.values())]
    director = {d.name for d in f.directors} | {c.director for c in f.director_checks}
    other = [(c.debtor, "[a company]" if c.is_company else "[an individual]") for c in f.ccjs]
    pairs = company + [(n, "[a director]") for n in director] + other
    for n, role in sorted((p for p in pairs if p[0] and len(p[0]) > 2), key=lambda p: len(p[0]), reverse=True):
        text = re.sub(re.escape(n), role, text, flags=re.I)
    return text


ROLE_LABEL = re.compile(r"\[((?:the company|a director|a company|an individual|the director|the individual|company|director|individual)(?: as named on the (?:application form|Companies House record|credit report))?)\]", re.I)


def unbracket(text: str) -> str:
    """The model sometimes copies the role labels with their brackets ("[The company] does..."). Show plain words instead.
    Only these exact labels are changed; fact references such as [F3] are left alone."""
    return ROLE_LABEL.sub(r"\1", text)


# ------------------------------------------------------------------ numbers
def numbers_in(text: str) -> set[float]:
    text = FACT_REF.sub(" ", text)
    out = set()
    for m in NUM.findall(text):
        try:
            out.add(float(m.rstrip(",").replace(",", "")))
        except ValueError:
            pass
    return out


def numbers_ok(text: str, allowed: set[float]) -> list[str]:
    """Every number the model wrote must appear in what it was given. Returns the offending numbers (empty = ok)."""
    return sorted(str(n) for n in numbers_in(text) - allowed)


def words_ok(text: str, max_words: int) -> list[str]:
    probs = []
    if len(text.split()) > max_words:
        probs.append(f"longer than {max_words} words")
    if re.search(r"approv|recommend", text, re.I):
        probs.append("contains approval or recommendation wording")
    return probs


# ------------------------------------------------------------------ the facts the review model sees
def review_input(f: Facts, pol: Policy, decision, kfs: list[KeyFigure]):
    """Returns (text sent to the model, {fact number: [Evidence]}). All names are removed. The outcome is stated as already decided."""
    lines, ev_map = [], {}

    def add(text, evidence=()):
        n = len(lines) + 1
        lines.append(f"[F{n}] {text}")
        ev_map[n] = [e for e in evidence if e is not None]
    _txt, _ev_s, _src = sector_text(f)
    if _txt:
        add(f"Business description ({_src}): {_txt}", [_ev_s])
    for k in kfs:
        add(f"{k.name}: {k.value if k.value is not None else 'not available'}", k.evidence)
    for r in decision.hard_rules + decision.soft_rules + decision.contradictions:
        label = pol.rule_info[r.rule_id].label
        kind = {"hard": "hard rule", "soft": "soft rule (flag raised = fail)", "contradiction": "cross-check"}[r.kind]
        add(f"{kind} '{label}': {r.status}" + (f"; value {r.value}" if r.value else "") + (f"; threshold {r.threshold}" if r.threshold else "")
            + (f"; note: {r.note}" if r.note else ""), r.evidence)
    for x in decision.not_assessed:
        add(f"Check not done: {x}")
    why = (decision.audit or {}).get("routing_reason")
    if why:
        add(f"Why the rules chose this outcome: {why}")
    head = (f"OUTCOME (decided by the rules; you must not change, question or recommend an outcome): {decision.outcome}. "
            f"Routed to: {decision.routed_to}. Confidence: {decision.confidence}.")
    text = scrub_roles(head + "\n" + "\n".join(lines), f)
    return text, ev_map


# ------------------------------------------------------------------ fallback summary
def template_summary(decision, kfs: list[KeyFigure], pol: Policy) -> str:
    kf = {k.name: k.value for k in kfs}
    show = lambda k, label: f"{label} {kf[k]}" if kf.get(k) else f"{label} not available"
    hard = decision.hard_rules + decision.contradictions
    flagged = [pol.rule_info[r.rule_id].label for r in hard + decision.soft_rules if r.status == "fail"]
    na = [pol.rule_info[r.rule_id].label for r in hard + decision.soft_rules if r.status == "unknown"]
    parts = [f"{decision.outcome} ({decision.routed_to}), confidence {decision.confidence}.",
             f"{show('revenue', 'Revenue')}; {show('profit_before_tax', 'profit before tax')}; {show('average_bank_balance', 'average month-end balance')}; "
             f"{show('existing_debt', 'existing borrowings')}; company age {kf.get('company_age') or 'not available'}.",
             "Rules flagged: " + (", ".join(flagged) if flagged else "none") + "."]
    if na:
        parts.append("Not assessed: " + ", ".join(na) + ".")
    return " ".join(parts)