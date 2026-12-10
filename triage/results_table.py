"""
Writes outputs/results_table.csv, outputs/results_summary.md and  outputs/results_table.docx.
Definitions [Assumption, stated so the numbers can be checked]:
  accuracy             = packs whose agent outcome equals the key's expected outcome / all packs
  false decline        = agent Auto-decline where the key expects any other outcome; rate = false declines / packs the key does NOT expect to be declined
  good application declined = key column good_application = Yes and agent outcome Auto-decline (the brief's zero target)
  missed decline       = key expects Auto-decline but the agent did not decline (safe direction: it went to a human or a request)
  referral rate        = packs routed to Standard or Senior review / all packs"""
import collections, csv, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from models import read_json

EXPECT = {"Standard": "Refer: standard review", "Decline": "Auto-decline", "Senior": "Refer: senior review", "Request info": "Request more info"}
ORDER = ["Auto-decline", "Request more info", "Refer: standard review", "Refer: senior review"]
data = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
out = Path("outputs")
key = list(csv.DictReader(open(data / "packs_master.csv", encoding="utf-8-sig")))

rows = []
for k in key:
    pid, want = k["pack_id"], EXPECT[k["expected_outcome"]]
    p = out / "results" / f"{pid}.json"
    r = read_json(p) if p.exists() else None
    got = r["outcome"] if r else "NO RESULT"
    sr = (r or {}).get("audit", {}).get("second_read", {})
    note = "; ".join((r or {}).get("drafts", {}).get("decline_sentences", [])) or ", ".join((r or {}).get("soft_flags", [])) or (r or {}).get("audit", {}).get("routing_reason", "")
    rows.append({"pack_id": pid, "group": k["group"], "description": k["description"], "expected_outcome": want, "agent_outcome": got,
                 "match": "yes" if got == want else "NO", "expected_role": k["expected_role"], "agent_role": (r or {}).get("routed_to", ""),
                 "role_match": "yes" if r and r["routed_to"] == k["expected_role"] else "NO", "confidence": (r or {}).get("confidence", ""),
                 "good_application": k["good_application"], "deciding_reason_or_flags": note,
                 "second_read": ", ".join(f"{a}: {v['verdict']}" for a, v in sr.items()),
                 "summary_source": (r or {}).get("summary", {}).get("source", ""), "figure_check": (r or {}).get("summary", {}).get("figure_check", "")})

n = len(rows); have = [x for x in rows if x["agent_outcome"] != "NO RESULT"]
match = [x for x in rows if x["match"] == "yes"]
not_expected_decline = [x for x in rows if x["expected_outcome"] != "Auto-decline"]
expected_decline = [x for x in rows if x["expected_outcome"] == "Auto-decline"]
false_dec = [x for x in not_expected_decline if x["agent_outcome"] == "Auto-decline"]
good_dec = [x for x in rows if x["good_application"].strip().lower() == "yes" and x["agent_outcome"] == "Auto-decline"]
missed = [x for x in expected_decline if x["agent_outcome"] != "Auto-decline"]
referred = [x for x in rows if x["agent_outcome"] in ("Refer: standard review", "Refer: senior review")]
conf = collections.Counter((x["agent_outcome"], x["confidence"]) for x in have)
cm = collections.Counter((x["expected_outcome"], x["agent_outcome"]) for x in rows)
pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"

L = [f"# Results on the {n} synthetic test packs", "",
     "Synthetic packs with a key written from the same generator: a perfect score means no failure was found on this set, not that the agent is proven accurate on real applications.", "",
     "| Measure | Result |", "|---|---|",
     f"| Packs with a saved result | {len(have)} of {n} |",
     f"| Accuracy (agent outcome = key) | {len(match)} of {n} ({pct(len(match), n)}) |",
     f"| Routed role matches key | {sum(1 for x in rows if x['role_match'] == 'yes')} of {n} |",
     f"| False declines (agent declined, key says otherwise) | {len(false_dec)} of {len(not_expected_decline)} packs not expected to be declined ({pct(len(false_dec), len(not_expected_decline))}); {[x['pack_id'] for x in false_dec] or 'none'} |",
     f"| Good applications auto-declined | {len(good_dec)}; {[x['pack_id'] for x in good_dec] or 'none'} |",
     f"| Missed declines (key says decline, agent did not) | {len(missed)} of {len(expected_decline)}; {[(x['pack_id'], x['agent_outcome']) for x in missed] or 'none'} |",
     f"| Referral rate (Standard or Senior review) | {len(referred)} of {n} ({pct(len(referred), n)}); key expects {sum(1 for x in rows if x['expected_outcome'] in ('Refer: standard review', 'Refer: senior review'))} |",
     f"| Summaries from the model that passed the number check | {sum(1 for x in have if x['summary_source'] == 'model' and x['figure_check'] == 'passed')} of {len(have)}; template fallback {sum(1 for x in have if x['summary_source'] == 'template')} |",
     f"| Declines confirmed by a second read of a scan | {sum(1 for x in rows if x['agent_outcome'] == 'Auto-decline' and 'agree' in x['second_read'])} |", "",
     "## Outcome counts (expected / agent)", "", "| Outcome | Key expects | Agent gave |", "|---|---|---|"]
for o in ORDER:
    L.append(f"| {o} | {sum(1 for x in rows if x['expected_outcome'] == o)} | {sum(1 for x in rows if x['agent_outcome'] == o)} |")
L += ["", "## Expected (rows) vs agent (columns)", "", "| Expected \\ Agent | " + " | ".join(ORDER) + " |", "|---|" + "---|" * len(ORDER)]
for e in ORDER:
    L.append(f"| {e} | " + " | ".join(str(cm.get((e, a), 0)) for a in ORDER) + " |")
L += ["", "## Confidence by outcome", "", "| Outcome | High | Medium | Low |", "|---|---|---|---|"]
for o in ORDER:
    L.append(f"| {o} | " + " | ".join(str(conf.get((o, c), 0)) for c in ("high", "medium", "low")) + " |")
L += ["", "## Per pack", "", "| Pack | Expected | Agent | Match | Confidence |", "|---|---|---|---|---|"]
L += [f"| {x['pack_id']} | {x['expected_outcome']} | {x['agent_outcome']} | {x['match']} | {x['confidence']} |" for x in rows]
(out).mkdir(exist_ok=True)
(out / "results_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
with open(out / "results_table.csv", "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

try:
    from docx import Document
    from docx.shared import Pt
    d = Document(); d.add_heading(f"Results on the {n} synthetic test packs", 1)
    for line in L[3:14]:
        if line.startswith("| ") and not line.startswith("| Measure") and "---" not in line:
            a, b = [c.strip() for c in line.strip("|").split("|", 1)]; d.add_paragraph(f"{a}: {b}")
    t = d.add_table(rows=1, cols=5); t.style = "Table Grid"
    for c, h in zip(t.rows[0].cells, ["Pack", "Expected", "Agent", "Match", "Confidence"]): c.text = h
    for x in rows:
        cells = t.add_row().cells
        for c, v in zip(cells, [x["pack_id"], x["expected_outcome"], x["agent_outcome"], x["match"], x["confidence"]]): c.text = v
    for row in t.rows:
        for c in row.cells:
            for p in c.paragraphs:
                for run in p.runs: run.font.size = Pt(9)
    d.save(out / "results_table.docx"); docx_note = "and outputs/results_table.docx"
except ImportError:
    docx_note = "(no .docx: python-docx not installed)"
print("\n".join(L[:20]))
print(f"\nwritten: outputs/results_summary.md, outputs/results_table.csv {docx_note}")