"""Stage 3e check: the two saved sector reads for each pack against the key column excluded_sector_business. Free; reads saved files only.
Run from the lenkie_agent folder after run_packs.py:   python triage/check_sector.py data"""

import csv, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from models import read_json

data = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
rows = list(csv.DictReader(open(data / "packs_master.csv", encoding="utf-8-sig")))
bad = 0
print(f"{'pack':6} {'key':5} {'read 1':8} {'read 2':8} result")
for r in rows:
    p = Path("outputs") / "results" / f"{r['pack_id']}.json"
    if not p.exists():
        print(f"{r['pack_id']:6} no result file"); bad += 1; continue
    sc = read_json(p)["audit"].get("sector_check", {})
    reads = sc.get("reads", ["?", "?"])
    key_yes = r["excluded_sector_business"].strip().upper().startswith("Y")
    got_yes = reads == ["yes", "yes"]
    ok = key_yes == got_yes
    bad += (not ok)
    print(f"{r['pack_id']:6} {r['excluded_sector_business']:5} {reads[0]:8} {reads[1]:8} {'ok' if ok else 'MISMATCH'}")
print(f"\n{len(rows) - bad} of {len(rows)} agree with the key (a 'yes' counts only if BOTH reads said yes)")