# AI Lead Triage for Lenkie

A prototype that reads a UK SME loan application pack and routes it to one of four outcomes: **auto-decline**, **request more information**, **refer to standard review** or **refer to senior review**. Language models read the documents. Plain Python applies the credit policy and sets the outcome, so every decision can be traced to one rule, one figure and one document page.

The system does not make lending decisions. A human underwriter makes the final call. All data in this repository is synthetic or public, and the policy is the illustrative sample from the project brief, not Lenkie's real policy.

## Contents

- [How it works](#how-it-works)
- [Credit policy](#credit-policy)
- [Repository layout](#repository-layout)
- [Setup](#setup)
- [Running the project](#running-the-project)
- [Results and their limits](#results-and-their-limits)
- [Design decisions](#design-decisions)
- [Known limitations](#known-limitations)

## How it works

![System architecture](docs/architecture.png)

*Amber boxes use a language model, teal boxes are plain Python, and grey boxes are inputs and outputs.*

1. **Read.** Model readers transcribe each PDF, and Python reads JSON and CSV files directly. Python then validates every figure: it checks the arithmetic, confirms that each cited quote appears on its page (for digital PDFs), and retries invalid output once. Missing data is recorded as missing and never guessed.
2. **Decide.** A model checks the business sector twice, and both reads must agree. Python applies the hard and soft rules from `config/policy.json`. A second read confirms any decline that rests on a scanned page. Python then sets the outcome and the confidence.
3. **Explain.** One model call writes a 30-second summary and flags risks the rules do not cover. Python checks that every number in the summary appears in the extracted facts, and falls back to a template if it does not. Each run is written to an append-only audit log with the inputs, outputs and policy version, so any decision can be replayed.

Each result contains the outcome and the role it is routed to, a confidence level (high, medium or low), every rule checked with a pass, fail or not-assessed status and its evidence (value, document and page), the key figures, the summary and the red flags.

### Principles

- **When unsure, refer.** A good application wrongly declined is lost, while a bad one wrongly referred costs an analyst a few minutes. Every uncertain path therefore ends in a referral, and an auto-decline needs a reliable, cited figure.
- **The model never decides.** It reads, extracts, summarises and flags. Outcomes come only from Python.
- **Policy is configuration.** Thresholds live in `config/policy.json`, never in prompts or code, and the policy version is recorded with every result.
- **Fairness.** Decisions use business finances and credit history only. Director names never reach the model, and name, nationality, gender, age and postcode are not used.
- **Evidence.** Every extracted figure carries its source document and page. Red flags are the model's opinion and never change the routing.

## Credit policy

The rules come from the sample policy in the project brief and from clarification decisions made during the project. Items that the brief does not state are marked `ASSUMPTION` in `config/policy.json`.

| Hard rule (a failure means auto-decline) | Threshold |
|---|---|
| UK limited company | Registered in the UK, legal form contains "limited company" |
| Trading history | At least 12 months |
| Annual revenue | At least £150,000 |
| County court judgments | No unsatisfied judgment, or combined total per debtor, over £5,000 in the last 12 months |
| Director bankruptcy or disqualification | None in the last 6 years |
| Company status | No liquidation, administration or winding-up |
| Excluded sector | Gambling, weapons, adult entertainment, cryptocurrency trading |
| Average month-end balance | Average of the last 3 month-end balances is positive |

| Soft rule (a flag) | Threshold |
|---|---|
| Revenue fall | Over 20% |
| Returned payments | 4 or more in 90 days |
| Other lenders | 3 or more |
| HMRC arrears | Any explicit evidence in the bank statements |
| Age of accounts | More than 12 months old |
| Accounts against bank inflows | More than 25% apart |

**Routing.** A failed hard rule gives auto-decline. A missing or unreadable required document gives request more information. Otherwise, a requested amount over £100,000, two or more soft flags, or documents that contradict each other give senior review, and everything else gives standard review. Credit scores are shown for information only because the policy sets no score threshold.

## Repository layout

```
app.py                 Streamlit demo: upload a pack and see the decision
config/                policy.json (rules and thresholds), lenders.json (known UK lenders)
extraction/            document readers: intake, application form, Companies House, accounts, bank, credit
triage/                loading, rules, routing, second read, audit log, batch runner and the test files
data/                  35 synthetic test packs, the answer key (packs_master.csv) and extraction truth files
new_packs/             18 further synthetic packs in different layouts (no answer key)
triage/fixtures/       fixtures used by test_loader.py
docs/                  architecture diagram
```

The following folders are created when the system runs and are not committed: `outputs/` (results, saved model answers, audit log), `uploads/` (packs uploaded in the demo) and `batch_out/` (batch results).

## Setup

Requirements: Python 3.10 or later. I developed the project on Windows with VS Code. The package list is in `requirements.txt`. `pypdf` enables the cited-page check on digital PDFs, and `python-docx` is only needed to write the Word version of the results table.

From the repository root:

```
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

Live runs call the Anthropic API (the model is set in `extraction/llm_common.py`). Set your key as an environment variable in the terminal that runs the project. Do not put it in a file or commit it:

```
$env:ANTHROPIC_API_KEY = "your-key-here"
```

(In Command Prompt use `set ANTHROPIC_API_KEY=your-key-here`.) The tests and all plan-only commands need no key.

## Running the project

Run every command from the repository root.

### 1. Check the installation (free, offline)

The tests use mock results and a fake model, so they need no API key and make no calls:

```
python triage/test_loader.py
python triage/test_models.py
python triage/test_rules.py
python triage/test_routing.py
python triage/test_second_read.py
python triage/test_steps.py
python triage/test_audit_log.py
python triage/test_ingest.py
python triage/test_run_batch.py
python triage/test_ui.py
python triage/test_progress.py
```

Each prints its number of passed checks and stops with an error if one fails. The rule and routing tests include boundary values for every threshold.

### 2. Demo app

```
python -m streamlit run app.py
```

The page has three tabs: **Upload a pack**, **Browse the test packs** and **All processed applications**. After you upload a pack, the page shows how many model calls it needs before anything is sent. A call limit (40 per pack by default) applies. After you tick the synthetic-data box and press **Confirm and run**, a checklist shows each stage as it finishes, followed by the outcome, the routing, the rules checked with their evidence, the key figures, the red flags and a draft message that is shown but never sent.

Optional environment variables: `LENKIE_DATA` (default `uploads`), `LENKIE_OUT` (default `outputs`), `LENKIE_KEY` (default `data`) and `LENKIE_CAP` (default `40`).

### 3. Triage a folder of packs

```
python triage/run_batch.py new_packs                                  # plan only: model calls needed per pack
python triage/run_batch.py new_packs --live --confirm-synthetic       # run every pack
python triage/run_batch.py --saved data                               # CSV for the 35 test packs from saved results
```

This writes `batch_out/results.csv` with the columns `pack_id,outcome,confidence,reason`, a `mapping.csv`, and one full JSON result per pack. A pack that errors or stops gets no decision: its row says `refer_standard`, low confidence, and "no decision was made", so it goes to a person and is never declined. Add `--max-calls` to change the batch limit (default 250).

A single pack can also be run with `python triage/ingest_pack.py <folder> --dry-run` or with `--live --confirm-synthetic`.

### 4. Evaluate against the answer key

`data/packs_master.csv` holds the answer key for the 35 test packs. When the saved model answers are present in `outputs/`, these commands replay the packs without any API call and write the results table:

```
python triage/run_packs.py data
python triage/results_table.py data
```

The saved answers are not stored in this repository. To reproduce the evaluation from scratch, run the packs live: `python triage/run_batch.py data/packs` (plan only) prints the expected cost, about 461 model calls for all 35 packs, and a live run of the whole folder needs `--max-calls` set above that estimate (for example 600), because retries can add calls.

## Results and their limits

On the 35 synthetic test packs:

| Measure | Result |
|---|---|
| Outcome matches the answer key | 35 of 35 |
| False declines (agent declined a pack the key does not expect to be declined) | 0 of 24 |
| Referral rate | 18 of 35 (51.4%); the key expects 18 |
| Summaries that passed the number check | 35 of 35, no template fallback |

I wrote the answer key and generated the test documents myself, so a perfect score means that I found no failure. It does not show the system is reliable on real applications. A further 18 packs in unfamiliar layouts (JSON and CSV files, some documents missing) each received a decision, but they have no answer key, so I can say only that their results follow the policy.

## Design decisions

- **Models read, Python decides.** Code applies the same policy every time, while a model can misread a figure or apply a rule loosely.
- **Validated, cited extraction.** Each reader returns a fixed schema with the page and printed line for every figure. Invalid output is rejected and retried, and missing values stay missing.
- **A second blind read before declining on a scan.** Scanned pages cannot be checked by Python, so a decline that rests on one needs a second read to agree, and otherwise the pack is referred.
- **Saved answers are stamped.** Each saved model answer records a hash of its input, so a changed input is asked again and a stale answer is never reused silently.
- **A SIC-code fallback for the sector check.** When the application form gives no business description, the Companies House SIC description is read instead and treated the same way. This goes beyond the brief and is weaker evidence, because a SIC code can be out of date.

## Known limitations

- The test set and answer key are self-built, and the generator that produced the documents is also mine.
- The second read is the same model reading the same page, so a repeated misreading would agree. It has not disagreed on live data yet.
- Red flags are unscored model opinion, and some are noisy.
- Real filed Companies House accounts and real bank statement layouts are untested.
- The 10% near-threshold margin (which changes only the confidence label) and the call limits (40 per pack, 250 per batch) are placeholders that I chose.
- The live path was run on the API for the batch of 18 packs, but I have not measured cost or speed in detail.
- Before any real data is used, the model provider's terms for personal data need legal review, and accuracy needs ongoing monitoring.

## Data and privacy

Every pack in this repository is synthetic. Do not upload real personal data to the demo or the batch runner.