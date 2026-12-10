
import csv, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingest_pack                                                 # also puts extraction/ on the path
from ingest_pack import ingest, report, DEFAULT_CAP                 # noqa: E402
from models import PackResult, read_json                            # noqa: E402
from policy import load_policy                                      # noqa: E402

CODE = {"Auto-decline": "auto_decline", "Request more info": "request_more_info",
        "Refer: standard review": "refer_standard", "Refer: senior review": "refer_senior"}
DEFAULT_MAX_CALLS = 250       # placeholder for the whole batch: set it after seeing real usage
ID_PREFIX = re.compile(r"\b(?:UP_[0-9a-f]{8}|[A-Z]{2}\d{2}|PACK-\d{2})/")


# ------------------------------------------------------------------ one CSV row from one saved result
def _cite(ev) -> str:
    """'accounts.pdf, page 2' from an Evidence (file name only; page left out when there is none)."""
    if ev is None: return ""
    return f"{Path(ev.document).name}, page {ev.page}" if ev.page is not None else Path(ev.document).name


def _fact(r, pol) -> str:
    """One rule as a phrase: 'Annual revenue minimum: £140,000 against £150,000 (accounts.pdf, page 2)'."""
    label = pol.rule_info[r.rule_id].label if r.rule_id in pol.rule_info else r.rule_id
    s = f"{label}: {r.value}" if r.value else label
    if r.threshold and r.value: s += f" against {r.threshold}"
    c = _cite(r.evidence[0]) if r.evidence else ""
    return s + (f" ({c})" if c else "")


def _tidy(s: str) -> str:
    """Drop the internal upload id and the template's 'page unknown' (JSON and CSV files have no page)."""
    return ID_PREFIX.sub("", s).replace(", page unknown", "").strip()


def reason_for(res: PackResult, pol) -> str:
    """1-2 sentences naming the rule, the number and the document. Built only from the rule results and evidence already in the result."""
    o = res.outcome
    if o == "Auto-decline":
        s = [_tidy(x) for x in res.drafts.decline_sentences[:2]]
        s = [x[len("Declined: "):] if x.startswith("Declined: ") else x for x in s]
        return " ".join((x[0].upper() + x[1:]).rstrip(".") + "." for x in s)
    if o == "Request more info":
        ask = " ".join(_tidy(x).rstrip(".") + "." for x in res.drafts.request_list[:2])
        # only checks that need a document the request asks for (a check left unknown for another reason, e.g. an undated bankruptcy entry, is not listed)
        asked = " ".join(res.drafts.request_list).lower()
        unk = [pol.rule_info[r.rule_id].label for r in res.hard_rules + res.soft_rules + res.contradictions
               if r.status == "unknown" and r.rule_id in pol.rule_info
               and any(pol.document_labels[d].lower() in asked for d in pol.rule_info[r.rule_id].documents)][:2]
        return f"{ask} Not assessed without it: {', '.join(unk)}." if unk else ask
    if o == "Refer: senior review":
        con = [r for r in res.contradictions if r.status == "fail"]
        if con:
            return f"Senior review because of a cross-check contradiction: {_fact(con[0], pol)}."
        if res.audit.get("amount_over_limit"):
            c = _cite(res.amount_requested_evidence[0]) if res.amount_requested_evidence else ""
            return (f"Senior review because the amount requested, {res.amount_requested}, is over the £{pol.routing.senior_amount_over:,.0f} limit"
                    + (f" ({c})." if c else "."))
        fl = [r for r in res.soft_rules if r.status == "fail"][:2]
        return "Senior review because two or more soft rules failed: " + "; ".join(_fact(r, pol) for r in fl) + "."
    # standard review
    passed = [r for r in res.hard_rules if r.status == "pass" and r.value and r.evidence]
    pick = next((r for r in passed if r.rule_id == "min_annual_revenue"), passed[0] if passed else None)
    s = "Standard review: no hard-rule failure, contradiction or senior trigger"
    if pick: s += f"; {_fact(pick, pol)} passed"
    fl = [r for r in res.soft_rules if r.status == "fail"][:1]
    s += "." + (f" One soft flag: {_fact(fl[0], pol)}." if fl else "")
    return s


def row_from_result(pack_id: str, res: PackResult, pol) -> dict:
    reason = reason_for(res, pol)
    if res.confidence == "low" and res.confidence_reasons:        # say why, so a low-confidence row is not read as a clean pass
        reason += " Confidence is low: " + "; ".join(res.confidence_reasons[:2]) + "."
    return {"pack_id": pack_id, "outcome": CODE[res.outcome], "confidence": res.confidence, "reason": reason}


def row_no_decision(pack_id: str, why: str) -> dict:
    """No decision was made (error, cap, needs a live run). The CSV still needs one of the four codes: refer to a human, lowest confidence."""
    return {"pack_id": pack_id, "outcome": "refer_standard", "confidence": "low",
            "reason": f"No decision was made by the agent ({why[:160]}); send this pack to a human reviewer."}


def write_csv(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:        # utf-8-sig so Excel shows the pound sign correctly
        w = csv.DictWriter(f, fieldnames=["pack_id", "outcome", "confidence", "reason"])
        w.writeheader(); w.writerows(rows)


# ------------------------------------------------------------------ mode 1: run a folder of packs
def pack_folders(root: Path) -> list[Path]:
    return sorted(d for d in root.iterdir() if d.is_dir())


def run_folder(root, out="batch_out", live=False, confirm=False, cap=DEFAULT_CAP, max_calls=DEFAULT_MAX_CALLS, pol=None, say=print):
    root, out = Path(root), Path(out)
    if live and not confirm:
        raise SystemExit("NOT RUN: --live also needs --confirm-synthetic (confirm that every pack is synthetic or public data). Nothing was sent.")
    pol = pol or load_policy()
    rows, mapping, used, plan_total = [], [], 0, 0
    for d in pack_folders(root):
        files = sorted(p for p in d.iterdir() if p.is_file())
        r = ingest(files, live=live, confirm_synthetic=confirm, cap=cap)
        say(f"--- {d.name}"); report(r)
        status, up = r["status"], r.get("pack", "")
        plan_total += (r.get("plan") or {}).get("total", 0)
        if not live:
            mapping.append({"pack_id": d.name, "upload_id": up, "status": status, "calls": "", "planned_calls": (r.get("plan") or {}).get("total", "")})
            continue
        calls = r.get("calls", 0); used += calls
        mapping.append({"pack_id": d.name, "upload_id": up, "status": status, "calls": calls, "planned_calls": (r.get("plan") or {}).get("total", "")})
        if status == "ok":
            res = r["run"]["result"]
            (out / "json").mkdir(parents=True, exist_ok=True)
            (out / "json" / f"{d.name}.json").write_text(res.model_dump_json(indent=1), encoding="utf-8")
            rows.append(row_from_result(d.name, res, pol))
        else:
            why = str(r.get("problems") or (r.get("run") or {}).get("error") or (r.get("run") or {}).get("needs_live") or status)
            (out / "json").mkdir(parents=True, exist_ok=True)
            (out / "json" / f"{d.name}.json").write_text(json.dumps({"pack_id": d.name, "upload_id": up, "status": status, "decision": None,
                                                                      "note": "No decision was made. Send this pack to a human reviewer.", "detail": why}, indent=1), encoding="utf-8")
            rows.append(row_no_decision(d.name, f"{status}: {why}"))
        if used >= max_calls:
            say(f"STOPPED: {used} model calls used, which reaches the batch limit of {max_calls}. Re-run to finish; saved answers are reused.")
            for rest in pack_folders(root)[len(mapping):]:
                rows.append(row_no_decision(rest.name, "batch call limit reached before this pack was run"))
                mapping.append({"pack_id": rest.name, "upload_id": "", "status": "not_run", "calls": 0, "planned_calls": ""})
            break
    if live:
        write_csv(out / "results.csv", rows)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "mapping.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["pack_id", "upload_id", "status", "calls", "planned_calls"]); w.writeheader(); w.writerows(mapping)
    if live:
        say(f"\nWrote {out / 'results.csv'} ({len(rows)} rows), {out / 'mapping.csv'} and {out / 'json'}{chr(92)}PACK-NN.json. Model calls used: {used}.")
        bad = [m["pack_id"] for m in mapping if m["status"] != "ok"]
        if bad: say(f"NO DECISION for: {bad}. Their CSV rows say refer_standard / low / no decision was made.")
    else:
        say(f"\nPLAN ONLY: about {plan_total} model calls in total for {len(mapping)} packs (second reads and some tagging cannot be counted yet). Nothing was sent.")
    return rows, mapping


# ------------------------------------------------------------------ mode 2: the 35 test packs, from saved results (no model, no cost)
def run_saved(data, out="batch_out", results_dir="outputs/results", pol=None, say=print):
    data, out, pol = Path(data), Path(out), pol or load_policy()
    ids = [r["pack_id"] for r in csv.DictReader(open(data / "packs_master.csv", encoding="utf-8-sig"))]
    rows, missing = [], []
    for pid in ids:
        p = Path(results_dir) / f"{pid}.json"
        if not p.exists():
            missing.append(pid); rows.append(row_no_decision(pid, "no saved result")); continue
        rows.append(row_from_result(pid, PackResult.model_validate(read_json(p)), pol))
    write_csv(out / "results_35.csv", rows)
    say(f"Wrote {out / 'results_35.csv'} ({len(rows)} rows)." + (f" No saved result for {missing}: run run_packs.py first." if missing else ""))
    return rows, missing


if __name__ == "__main__":
    a = sys.argv[1:]
    def opt(name, default, cast=str):
        global a
        if name in a:
            i = a.index(name); v = cast(a[i + 1]); a = a[:i] + a[i + 2:]; return v
        return default
    out, cap, mx = opt("--out", "batch_out"), opt("--cap", DEFAULT_CAP, int), opt("--max-calls", DEFAULT_MAX_CALLS, int)
    saved = opt("--saved", None)
    if saved:
        run_saved(saved, out)
    else:
        args = [x for x in a if not x.startswith("--")]
        if not args or not Path(args[0]).is_dir():
            sys.exit("give the folder that holds the PACK-NN folders (e.g. new_packs)")
        run_folder(args[0], out, live="--live" in a, confirm="--confirm-synthetic" in a, cap=cap, max_calls=mx)
