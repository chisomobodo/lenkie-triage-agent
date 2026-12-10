""" the rule engine. Plain Python; every number comes from config/policy.json.
Each rule returns pass, fail or unknown (never guesses). For soft rules, 'fail' means the warning flag is raised.
Unknown never becomes a decline: the routing step (stage 3c) turns unknown into a referral or a request."""
import re
from calendar import monthrange
from datetime import date, timedelta
from facts import Facts, Fv
from models import RuleResult, Evidence
from policy import Policy

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def money(x): return f"£{x:,.0f}" if x >= 0 else f"-£{-x:,.0f}"


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, monthrange(y, m)[1]))


def months_between(a: date, b: date) -> int:
    """Whole months from a to b (a=2025-11-16, b=2026-11-16 gives 12; b=2026-11-15 gives 11)."""
    return (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)


def parse_date_in_text(text):
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})", text or "")
    if not m or m.group(2)[:3].lower() not in MONTHS:
        return None
    try:
        return date(int(m.group(3)), MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    except ValueError:
        return None


def norm_name(s):
    s = (s or "").lower().replace("&", "and").replace("limited", "ltd")
    return re.sub(r"[^a-z0-9]", "", s)


def tok(s): return set(re.findall(r"[a-z0-9]+", (s or "").lower()))


def R(rule_id, kind, status, value=None, threshold=None, evidence=None, note=""):
    return RuleResult(rule_id=rule_id, kind=kind, status=status, value=value, threshold=threshold,
                      evidence=[e for e in (evidence or []) if e is not None], note=note)


def ev_of(*fvs):
    return [f.ev for f in fvs if isinstance(f, Fv) and f.ev is not None]


# ------------------------------------------------------------------ shared helper: accounts vs bank
def bank_annualised(f: Facts):
    n = len(f.monthly_inflows)
    return None if n < 3 else sum(f.monthly_inflows.values()) / n * 12


def mismatch(f: Facts, pol: Policy):
    """Returns (status, detail): 'flag', 'ok' or 'skip' with a reason. Revenue = most recent accounts."""
    rev, end, start = f.turnover_current.value, f.period_end.value, f.period_start.value
    app = f.application_date.value
    ann = bank_annualised(f)
    if rev is None or end is None or app is None or ann is None:
        return "skip", "revenue, dates or at least 3 months of bank data missing"
    if rev <= 0:
        return "skip", "accounts revenue is not positive"
    if start is not None and months_between(start, end) < 11:   # period shorter than a year: not comparable
        return "skip", "accounts period is shorter than 12 months"
    if app > add_months(end, pol.soft_rules.accounts_max_age_months):
        return "skip", "accounts are too old to compare with the bank data"
    diff = abs(rev - ann) / rev * 100
    return ("flag" if diff > pol.soft_rules.accounts_bank_mismatch_percent_over else "ok"), f"accounts revenue {money(rev)} vs annualised bank inflows {money(ann)} ({diff:.1f}% apart)"


def mismatch_diff(f: Facts, pol: Policy):
    """Percentage gap between accounts revenue and annualised bank inflows, or None when the comparison is skipped."""
    if mismatch(f, pol)[0] == "skip":
        return None
    return abs(f.turnover_current.value - bank_annualised(f)) / f.turnover_current.value * 100


# ------------------------------------------------------------------ hard rules
def uk_company(f, pol):
    u = pol.hard_rules.uk_company
    reg, form = f.registered_in.value, f.legal_form.value
    if not reg or not form:
        return R("uk_company", "hard", "unknown", note="registered-in or legal form missing")
    ev = ev_of(f.registered_in, f.legal_form)
    ok_reg = reg.strip().lower() in [x.lower() for x in u.registered_in_accepted]
    if ok_reg and u.legal_form_must_contain.lower() in form.lower():
        return R("uk_company", "hard", "pass", f"{form}, {reg}", evidence=ev)
    if reg.strip().lower() in [x.lower() for x in u.overseas_examples]:
        return R("uk_company", "hard", "fail", f"{form}, registered in {reg}", "UK-registered limited company", ev)
    return R("uk_company", "hard", "unknown", f"{form}, {reg}", evidence=ev, note="registered-in or legal form not recognised; refer to a person")


def min_trading_months(f, pol):
    inc, app = f.incorporation_date.value, f.application_date.value
    if inc is None or app is None:
        return R("min_trading_months", "hard", "unknown", note="incorporation or application date missing")
    n, thr = months_between(inc, app), pol.hard_rules.min_trading_months
    return R("min_trading_months", "hard", "pass" if n >= thr else "fail", str(n), str(thr), ev_of(f.incorporation_date))


def min_annual_revenue(f, pol):
    rev, thr = f.turnover_current.value, pol.hard_rules.min_annual_revenue
    if rev is None:
        return R("min_annual_revenue", "hard", "unknown", threshold=money(thr), note="no revenue figure")
    ev = ev_of(f.turnover_current)
    if rev >= thr:
        return R("min_annual_revenue", "hard", "pass", money(rev), money(thr), ev)
    st, detail = mismatch(f, pol)
    if st == "flag":
        return R("min_annual_revenue", "hard", "unknown", money(rev), money(thr), ev, f"conflict with bank data, refer not decline ({detail})")
    s, e = f.period_start.value, f.period_end.value
    if s and e and months_between(s, e) < 11:
        return R("min_annual_revenue", "hard", "unknown", money(rev), money(thr), ev, "accounts cover less than 12 months; annual revenue not determinable")
    return R("min_annual_revenue", "hard", "fail", money(rev), money(thr), ev)


def ccj(f, pol):
    c = pol.hard_rules.ccj
    app = f.application_date.value
    if not f.ccj_assessable or app is None:
        return R("ccj", "hard", "unknown", threshold=money(c.max_single), note="credit report CCJ section not usable")
    cutoff = add_months(app, -c.window_months)
    per, unknown_ev, fail_ev, unknown = {}, [], [], False
    for j in f.ccjs:
        st = (j.status or "").lower()
        if "unsatisfied" not in st and "satisfied" in st:
            continue                                    # satisfied CCJs do not count
        if "unsatisfied" not in st:
            unknown = True; unknown_ev.append(j.ev); continue
        if j.judgment_date is None or j.amount is None:
            unknown = True; unknown_ev.append(j.ev); continue
        if j.judgment_date <= cutoff:                   # not within the last 12 months
            continue
        per.setdefault(j.debtor, []).append(j)
    for debtor, js in per.items():
        tot = sum(j.amount for j in js)
        if any(j.amount > c.max_single for j in js) or tot > c.max_combined:
            fail_ev += [j.ev for j in js]
            return R("ccj", "hard", "fail", money(tot), money(c.max_combined), fail_ev, f"unsatisfied against {debtor}")
    if unknown:
        return R("ccj", "hard", "unknown", evidence=unknown_ev, note="a CCJ amount, date or status could not be read; refer")
    ev = [j.ev for js in per.values() for j in js]
    return R("ccj", "hard", "pass", "none over the limits" if not per else money(sum(j.amount for js in per.values() for j in js)), money(c.max_combined), ev)


def director_history(f, pol):
    app, yrs = f.application_date.value, pol.hard_rules.director_history_years
    current = [d for d in f.directors if (d.status or "current").lower().startswith("current")]
    if not current or app is None:
        return R("director_history", "hard", "unknown", note="no current directors listed or no application date")
    cutoff = add_months(app, -12 * yrs)
    unknown, notes = False, []
    for d in current:
        chk = next((c for c in f.director_checks if tok(c.director) == tok(d.name)), None)
        if chk is None or chk.result_text is None:
            unknown = True; notes.append(f"no check result for a director"); continue
        t = chk.result_text.lower()
        if "none" in t and "recorded" in t:
            continue
        if "bankrupt" in t or "disqualif" in t:
            when = parse_date_in_text(chk.result_text)
            if when is None:
                unknown = True; notes.append("a bankruptcy or disqualification has no readable date"); continue
            if when > cutoff:
                return R("director_history", "hard", "fail", chk.result_text, f"none in the last {yrs} years", ev_of(Fv(ev=chk.ev)))
        else:
            unknown = True; notes.append("a director check result was not understood")
    if unknown:
        return R("director_history", "hard", "unknown", note="; ".join(sorted(set(notes))))
    return R("director_history", "hard", "pass", "no bankruptcy or disqualification in the period", f"{yrs} years", [c.ev for c in f.director_checks])


def company_status(f, pol):
    txt = f.company_status.value
    if not txt:
        return R("company_status", "hard", "unknown", note="company status missing")
    quote = f.company_status.ev.quote if f.company_status.ev else ""
    hay = f"{txt} {quote}".lower()
    hit = next((k for k in pol.hard_rules.company_status_keywords if k in hay), None)   # search BOTH the status text and its quote
    ev = ev_of(f.company_status)
    return R("company_status", "hard", "fail", txt, "not in liquidation, administration or winding-up", ev) if hit else R("company_status", "hard", "pass", txt, evidence=ev)


def excluded_sector(f, pol):
    s = f.sector
    via = f" (read from the {s.source})" if s.source and s.source != "application form" else ""      # say when the text was the Companies House fallback
    if s.status == "yes":
        return R("excluded_sector", "hard", "fail", f"{s.sector}{via}", "not in an excluded sector", [s.ev])
    if s.status == "no":
        return R("excluded_sector", "hard", "pass", f"not an excluded sector{via}", evidence=[s.ev])
    return R("excluded_sector", "hard", "unknown", note="sector unclear or not yet checked; refer with a flag, never decline")


def average_balance(f, pol):
    n = pol.hard_rules.balance_months
    keys = sorted(f.month_end_balances)[-n:]
    if len(keys) < n:
        return R("average_balance", "hard", "unknown", note=f"fewer than {n} month-end balances")
    avg = sum(f.month_end_balances[k] for k in keys) / n
    ev = [f.month_end_evidence[k] for k in keys if k in f.month_end_evidence]
    thr = pol.hard_rules.min_average_balance_exclusive
    return R("average_balance", "hard", "pass" if avg > thr else "fail", money(avg), "above £0", ev)


# ------------------------------------------------------------------ soft rules (fail = flag raised)
def revenue_fall(f, pol):
    cur, pri = f.turnover_current.value, f.turnover_prior.value
    if cur is None or pri is None or pri <= 0:
        return R("revenue_fall", "soft", "unknown", note="two years of revenue not available")
    fall = (pri - cur) / pri * 100
    thr = pol.soft_rules.revenue_fall_percent_over
    return R("revenue_fall", "soft", "fail" if fall > thr else "pass",
             (f"{fall:.1f}% fall" if fall > 0 else f"no fall: revenue rose {-fall:.1f}%") + f" ({money(pri)} to {money(cur)})", f"over {thr:g}%", ev_of(f.turnover_current, f.turnover_prior))


def no_tags(rule_id):
    return R(rule_id, "soft", "unknown", note="bank statement not available or its lines were not tagged")


def returned_payments(f, pol):
    if not f.bank_tags_ok: return no_tags("returned_payments")
    n, thr = len(f.returned_payments), pol.soft_rules.returned_payments_flag_at
    return R("returned_payments", "soft", "fail" if n >= thr else "pass", str(n), f"{thr} or more", f.returned_payments if n >= thr else [])


def other_lenders(f, pol):
    if not f.bank_tags_ok: return no_tags("other_lenders")
    n, thr = len(f.lender_evidence), pol.soft_rules.distinct_lenders_flag_at
    ev = [e for v in f.lender_evidence.values() for e in v[:1]]
    return R("other_lenders", "soft", "fail" if n >= thr else "pass", f"{n}: {', '.join(sorted(f.lender_evidence))}" if n else "0", f"{thr} or more", ev if n >= thr else [])


def hmrc_overdue(f, pol):
    if not f.bank_tags_ok: return no_tags("hmrc_overdue")
    n = len(f.hmrc_evidence)
    return R("hmrc_overdue", "soft", "fail" if n else "pass", f"{n} item(s) of explicit HMRC evidence", "any explicit evidence", f.hmrc_evidence[:3],
             "only the bank statements are searched in this prototype")


def accounts_age(f, pol):
    end, app = f.period_end.value, f.application_date.value
    if end is None or app is None:
        return R("accounts_age", "soft", "unknown", note="accounts period end or application date missing")
    limit = add_months(end, pol.soft_rules.accounts_max_age_months)
    return R("accounts_age", "soft", "fail" if app > limit else "pass", f"period ended {end}", f"more than {pol.soft_rules.accounts_max_age_months} months before {app}", ev_of(f.period_end))


# ------------------------------------------------------------------ contradictions (go to senior review)
def accounts_bank_mismatch(f, pol):
    st, detail = mismatch(f, pol)
    if st == "flag":
        return R("accounts_bank_mismatch", "contradiction", "fail", detail, f"over {pol.soft_rules.accounts_bank_mismatch_percent_over:g}% apart", ev_of(f.turnover_current))
    return R("accounts_bank_mismatch", "contradiction", "pass" if st == "ok" else "unknown", detail if st == "ok" else None, note="" if st == "ok" else f"skipped: {detail}")


def company_details(f, pol):
    out = []
    for label, d, fn in (("name", f.names, norm_name), ("number", f.numbers, lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower()))):
        present = {k: v for k, v in d.items() if v.value}
        if len({fn(v.value) for v in present.values()}) > 1:
            return R("company_details", "contradiction", "fail", f"company {label} differs: " + "; ".join(f"{k}: {v.value}" for k, v in present.items()), evidence=[v.ev for v in present.values()])
    return R("company_details", "contradiction", "pass", "name and number agree across documents")


HARD = [uk_company, min_trading_months, min_annual_revenue, ccj, director_history, company_status, excluded_sector, average_balance]
SOFT = [revenue_fall, returned_payments, other_lenders, hmrc_overdue, accounts_age]
CONTRA = [accounts_bank_mismatch, company_details]


def evaluate(f: Facts, pol: Policy) -> dict:
    return {"hard": [r(f, pol) for r in HARD], "soft": [r(f, pol) for r in SOFT], "contradictions": [r(f, pol) for r in CONTRA]}