# Pack Build Proposal (DRAFT for user approval; nothing built or run yet)

Recommendations by Claude, not from the brief. The brief only says to build about 30 packs from public or synthetic data, written with a script where useful, with an answer key.

## 1. Folder layout
```
lenkie-triage/
  data/
    packs_master.csv          one row per pack: every fact plus expected outcome
    packs/ST01/ ... DC11/     generated documents, one folder per pack
    packs_zip/ST01.zip ...    one zip per pack for the demo
    answer_key.csv            expected outcome, role, rules, good application?
    extraction_truth/ST01.json  correct extracted figures (for the Week 2 accuracy check)
  generator/                  the script and document templates
```

## 2. Master table columns (packs_master.csv)
- Identity: pack_id, group, description, expected_outcome, expected_role, good_application, rules_expected.
- Application form: company_name, company_number, application_date (16 Nov 2026 for all), amount_requested, purpose, business_description, fake contact details.
- Companies House: legal_form, registered_in (UK or overseas), incorporation_date, company_status (active, liquidation, administration, winding-up petition), invented directors (name, appointed), director bankruptcy or disqualification date.
- Accounts: accounts_type (full, management, abridged), period_end_current, revenue_current, revenue_prior (blank if one year), profit, existing_debt.
- Bank statements: months_provided, month_end_balances, monthly_inflows, bounced_payments_90d, lender_payees, hmrc_event (none, time-to-pay, penalty, overdue), last_transaction_date, format (CSV, digital PDF, scanned PDF).
- Credit report: company_score, director_scores, CCJs (amount, status, judgment_date, registration_date, against company or director), defaults.
- Presence flags: include_application, include_ch, include_accounts, include_bank, include_credit, degrade_quality.

Dates are stored as offsets from 16 Nov 2026 (for example "judgment 5 months ago") and converted by the script. Boundary packs use exact dates.

## 3. Document templates
- One template per document type, each stamped "SYNTHETIC".
- Two or three layout variants per type, so the extraction test is not too uniform.
- Figures sit on known pages, so the cited document and page can be checked.
- Scanned and poor-quality versions are made by degrading a generated PDF.

## 4. Extra outputs from the script
- extraction_truth JSON per pack: the correct figures and where they appear, for the Week 2 accuracy check.
- Consistency check: the script confirms that the facts in each row really give the expected outcome under the confirmed rules.

## 5. Order of work
1. Agree the table columns and layout (this proposal).
2. Fill the 35 rows in packs_master.csv from the approved plan.
3. Build the bank-statement template first (the brief's suggested first document), check it, then add the other four.
4. Generate all packs, spot-check by eye, then lock the test set before running the agent.

## 6. Caution
Script-made packs look more uniform than real ones. Keep some packs scanned and a few hand-edited, and say so in the write-up.
