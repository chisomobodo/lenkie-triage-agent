"""model tagging of bank transactions (replaces keyword rules that only fit the synthetic wording).

The model reads each DISTINCT outgoing or zero-amount description once and tags it:
  returned_payment      a payment that bounced: returned or unpaid direct debit, unpaid item, refused payment,
                        payment failed for insufficient funds (counts towards soft rule 2)
  returned_payment_fee  the bank's FEE for a bounced payment (not counted again: the fee belongs to the same event)
  lender_repayment      repayment to a business-finance or loan provider (soft rule 3); lender_name is required
  hmrc_evidence         explicit HMRC trouble: time-to-pay instalment, penalty, interest, late-payment, overdue
                        (soft rule 4). Routine HMRC payments (VAT, PAYE, corporation tax) are NOT evidence.
  none                  anything else (includes credit-card repayments, leasing, mortgages, bank charges, suppliers)
Definitions follow the approved soft-rule definitions. Lines with money in are never sent to the model (less personal data); zero-amount notice lines are sent, because a returned direct debit is often printed with no amount.
Python then counts everything: bounced payments in the last 90 days, distinct lenders, HMRC evidence.
Lender names are matched to config/lenders.json; unlisted or ambiguous lenders are flagged for a human, not dropped.
Where the model and the old keyword rules disagree, the line is flagged (disagreement lowers confidence later).


"""
import json, sys
from datetime import timedelta
from pathlib import Path

from llm_common import call_tool_content, save_attempt
from common import norm

CATS = ["returned_payment", "returned_payment_fee", "lender_repayment", "hmrc_evidence", "none"]
TOOL = {"name": "submit_tags", "description": "Tag each numbered bank transaction description.",
        "input_schema": {"type": "object", "required": ["tags"], "properties": {"tags": {
            "type": "array", "items": {"type": "object", "required": ["i", "category"], "properties": {
                "i": {"type": "integer"}, "category": {"type": "string", "enum": CATS},
                "lender_name": {"type": ["string", "null"], "description": "Only for lender_repayment: the lender as named"},
                "reason": {"type": "string", "description": "A few words"}}}}}}}
PROMPT = """Tag every numbered bank transaction description (payments out of, or notices on, a UK business account). Call submit_tags
with exactly one tag per number.
- returned_payment: a payment that bounced or failed (returned or unpaid direct debit, unpaid item, refused or dishonoured
  payment, insufficient funds).
- returned_payment_fee: the bank's charge or fee for a bounced payment.
- lender_repayment: a repayment to a business-finance or loan provider (loan, merchant cash advance, invoice or asset
  finance). Give lender_name. NOT credit-card repayments, leasing, mortgages, bank charges or ordinary suppliers.
- hmrc_evidence: explicit HMRC trouble only: time-to-pay instalment, penalty, interest, late-payment charge, overdue amount.
  Routine HMRC payments (VAT, PAYE, corporation tax) are none.
- none: everything else.
If a description is ambiguous, choose none, and say why in reason. Do not guess lender names; copy them as written."""
CHUNK = 80


def load_lenders(path=Path("config/lenders.json")):
    d = json.load(open(path))
    return d["lenders"], d.get("ambiguous_product", {})


def canonical_lender(name, known, ambiguous):
    """Match a lender name to the known list. Returns (canonical name, status): listed / ambiguous_product / unlisted."""
    n = norm(name)
    hits = [k for k in list(known) + list(ambiguous) if norm(k) and norm(k) in n]
    if not hits:
        return name.strip(), "unlisted"
    best = max(hits, key=lambda k: len(norm(k)))
    return best, ("ambiguous_product" if best in ambiguous else "listed")


def validate(tags, n):
    """Python checks: every number exactly once, valid category, lender_name only for lender_repayment."""
    probs, seen = [], set()
    for t in tags:
        i, c = t.get("i"), t.get("category")
        if not isinstance(i, int) or not (0 <= i < n):
            probs.append(f"bad index {i!r}"); continue
        if i in seen:
            probs.append(f"index {i} tagged twice")
        seen.add(i)
        if c not in CATS:
            probs.append(f"index {i}: bad category {c!r}")
        if c == "lender_repayment" and not (t.get("lender_name") or "").strip():
            probs.append(f"index {i}: lender_repayment without lender_name")
    probs += [f"index {i} not tagged" for i in range(n) if i not in seen]
    return probs


def tag_descriptions(descs, model_call=call_tool_content, pack="tags", replay=None):
    """descs = list of distinct description strings. Returns {description: {category, lender_name, reason}}, problems.
    replay: optional function(name) -> (raw, usage) that returns a SAVED answer instead of calling the model (no API cost)."""
    result, problems = {}, []
    for start in range(0, len(descs), CHUNK):
        chunk = descs[start:start + CHUNK]
        text = "\n".join(f"{i} | {d}" for i, d in enumerate(chunk))
        extra, tags = "", []
        for attempt in (1, 2):
            name = f"{pack}_tags_{start}_attempt{attempt}"
            if replay:
                raw, usage = replay(name)
            else:
                raw, usage = model_call(TOOL, PROMPT + extra, text=text, max_tokens=4000)
                save_attempt(name, raw, usage)
            tags = raw.get("tags", []) if not raw.get("_no_tool_call") else []
            probs = validate(tags, len(chunk)) if tags else ["model did not call the tool"]
            if not probs:
                break
            extra = "\nPrevious attempt had problems. Tag every number exactly once using only the allowed categories."
        if probs:
            problems += [f"chunk {start}: {p}" for p in probs]
            continue   # these lines stay untagged -> reported, never guessed
        for t in tags:
            result[chunk[t["i"]]] = {"category": t["category"], "lender_name": t.get("lender_name"), "reason": t.get("reason", "")}
    return result, problems


def keyword_category(d):
    """The OLD keyword rules (fit synthetic wording only), kept only to flag disagreement with the model."""
    u = d.upper()
    if u.startswith("UNPAID DD"): return "returned_payment"
    if "LOAN REPAYMENT" in u: return "lender_repayment"
    if u.startswith("HMRC"): return "hmrc_evidence"
    return "none"


def taggable(t):
    """Lines sent to the model: payments out, and zero-amount notice lines (a returned direct debit is often shown with
    no amount at all). Lines with money IN are never sent: less personal data, and they cannot be payments we count."""
    return bool(t["money_out"]) or not t["money_in"]


def summarise(txns, tagmap, known, ambiguous):
    """txns = list of dicts {date, description, money_in, money_out, source_file, page}. All counting is plain Python."""
    last = max(t["date"] for t in txns)
    start90 = last - timedelta(days=89)
    bounced, lenders, hmrc, flags, untagged = [], {}, [], [], 0
    for t in txns:
        if not taggable(t):
            continue
        tag = tagmap.get(t["description"])
        if tag is None:
            untagged += 1; continue
        ev = {"description": t["description"], "date": str(t["date"]), "document": t["source_file"], "page": t["page"]}
        c = tag["category"]
        if c == "returned_payment" and t["date"] >= start90:
            bounced.append(ev)
        elif c == "lender_repayment":
            name, status = canonical_lender(tag["lender_name"], known, ambiguous)
            if status == "ambiguous_product":
                flags.append(f"{t['description']!r}: {name} also issues credit cards; counted as a loan only because the model read it as one")
            elif status == "unlisted":
                flags.append(f"lender {name!r} is not in the known-lender list (counted; human to confirm)")
            lenders.setdefault(name, []).append(ev)
        elif c == "hmrc_evidence":
            hmrc.append(ev)
        if keyword_category(t["description"]) != c and (keyword_category(t["description"]) != "none" or c != "none"):
            if not (c == "returned_payment_fee" and keyword_category(t["description"]) == "none"):
                flags.append(f"model says {c} but keyword rule says {keyword_category(t['description'])}: {t['description']!r}")
    if untagged:
        flags.append(f"{untagged} outgoing lines could not be tagged (counts may be understated)")
    return {"bounced_payments_in_last_90_days": len(bounced), "bounced_evidence": bounced,
            "distinct_lenders": sorted(lenders), "lender_evidence": lenders, "hmrc_evidence": hmrc,
            "flags": sorted(set(flags)), "untagged_lines": untagged}


def run_tests(data: Path, model_call=call_tool_content):
    tests = json.load(open(data / "tag_tests.json"))["lines"]
    known, amb = load_lenders()
    descs = sorted({t["description"] for t in tests})
    tagmap, problems = tag_descriptions(descs, model_call, pack="tagtest")
    wrong = []
    for t in tests:
        got = tagmap.get(t["description"])
        if got is None:
            wrong.append((t["description"], t["expected"], "UNTAGGED")); continue
        ok = got["category"] == t["expected"]
        if ok and t["expected"] == "lender_repayment":
            ok = canonical_lender(got["lender_name"] or "", known, amb)[0] == t["lender"]
        if not ok:
            wrong.append((t["description"], t["expected"] + (f"/{t['lender']}" if t.get("lender") else ""),
                          got["category"] + (f"/{got['lender_name']}" if got.get("lender_name") else "")))
    # the cases that matter most: anything bad that was NOT caught lowers the count (under-flag) or a good one wrongly flagged
    print(f"lines: {len(tests)}  correct: {len(tests) - len(wrong)}  wrong: {len(wrong)}  problems: {problems}")
    for w in wrong:
        print("  WRONG:", w)
    return wrong


def run_packs(data: Path, pack_ids, model_call=call_tool_content):
    from bank_extract import parse_csv
    known, amb = load_lenders()
    for pid in pack_ids:
        st = parse_csv(data / "packs" / pid / "bank_statements.csv")
        txns = [t.model_dump() for t in st.txns]
        descs = sorted({t["description"] for t in txns if taggable(t)})
        tagmap, problems = tag_descriptions(descs, model_call, pack=pid)
        s = summarise(txns, tagmap, known, amb)
        truth = json.load(open(data / "extraction_truth" / f"{pid}_bank.json"))
        errs = []
        if s["bounced_payments_in_last_90_days"] != truth["bounced_payments_in_last_90_days"]:
            errs.append(f"bounced got {s['bounced_payments_in_last_90_days']} truth {truth['bounced_payments_in_last_90_days']}")
        if s["distinct_lenders"] != sorted(truth["distinct_lenders"]):
            errs.append(f"lenders got {s['distinct_lenders']} truth {sorted(truth['distinct_lenders'])}")
        if sorted({e["description"] for e in s["hmrc_evidence"]}) != sorted(set(truth["hmrc_evidence"])):
            errs.append(f"hmrc got {[e['description'] for e in s['hmrc_evidence']]} truth {truth['hmrc_evidence']}")
        json.dump(s, open(Path("outputs") / f"{pid}_tags_summary.json", "w"), indent=1)
        print(f"{pid}: unique outgoing descriptions={len(descs)} problems={problems} flags={s['flags']} "
              f"-> {'MATCHES KEY' if not errs and not problems else 'DIFFERS FROM KEY: ' + '; '.join(errs)}")


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    data = Path(args[0]) if args else Path("data")
    Path("outputs").mkdir(exist_ok=True)
    if "--test" in sys.argv:
        run_tests(data)
    elif "--packs" in sys.argv:
        run_packs(data, args[1:] or ["ST05", "SR07", "SR03", "ST06"])
    else:
        print(__doc__)