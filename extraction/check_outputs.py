"""Lists which saved extraction outputs exist, pack by pack. Reads only file names; no API calls, no cost.

"""
import sys
from pathlib import Path

root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data")
out = Path("outputs")
saved = {p.name for p in out.glob("*.json")} if out.exists() else set()


def has(prefix):                      # any attempt file starting with this prefix
    return any(n.startswith(prefix) for n in saved)


# document file name -> how it is read and what its saved output is called
checks = [("companies_house_record.pdf", "CH record", lambda p, f: has(f"{p}_ch_attempt")),
          ("application_form.pdf", "application form", lambda p, f: has(f"{p}_app_attempt")),
          ("application_form.json", "application form (JSON)", lambda p, f: f"{p}_app_json.json" in saved),
          ("accounts.pdf", "accounts", lambda p, f: has(f"{p}_accounts_attempt")),
          ("credit_report.pdf", "credit report", lambda p, f: has(f"{p}_credit_attempt")),
          ("bank_statements.pdf", "bank (PDF)", lambda p, f: has(f"{p}_bank_attempt")),
          ("bank_statements.csv", "bank (CSV)", None),     # plain Python, nothing saved, free to rerun
          ]
missing, total = {}, {}
for pack in sorted(d for d in (root / "packs").iterdir() if d.is_dir()):
    for fname, label, test in checks:
        if (pack / fname).exists() and test is not None:
            total[label] = total.get(label, 0) + 1
            if not test(pack.name, fname):
                missing.setdefault(label, []).append(pack.name)
intake = {p.name.split("_intake")[0] for p in out.glob("*_intake.json")} if out.exists() else set()
n_packs = sum(1 for d in (root / "packs").iterdir() if d.is_dir())
print(f"Packs in data/packs: {n_packs}\n")
for label in total:
    miss = missing.get(label, [])
    print(f"{label:24} saved {total[label] - len(miss)} of {total[label]}" + (f"   NOT FOUND: {' '.join(miss)}" if miss else ""))
print(f"{'intake':24} saved {len(intake)} of {n_packs}" + (f"   NOT FOUND: {' '.join(sorted(p.name for p in (root/'packs').iterdir() if p.is_dir() and p.name not in intake))}" if len(intake) < n_packs else ""))
print(f"{'bank tagging':24} saved {sum(1 for n in saved if '_tags_' in n)} files")