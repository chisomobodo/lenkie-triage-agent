# Soft-Rule Definitions: APPROVED by the user (16 Nov 2026, "approve all")

Status: user-approved working definitions for the prototype. They are not from the brief or confirmed by Lenkie. Numeric tolerances live in the config file and may be tuned on the test set. Soft flags only push a lead toward senior review (two or more flags); they never cause a decline.

| # | Brief wording | Approved definition |
|---|---|---|
| 1 | Revenue fell by more than 20% year on year | (prior-year revenue minus current-year revenue) divided by prior-year revenue is greater than 20%. Exactly 20% is not flagged. Uses the two most recent consecutive accounting years. |
| 2 | More than 3 returned or bounced payments in the last 90 days | Flag at 4 or more. Count returned direct debits, unpaid items and payments failed for insufficient funds. Window: the 90 days ending on the last transaction date in the bank statements. |
| 3 | Payments to 3 or more other lenders | Flag when payments to 3 or more distinct lenders appear. Lender = a business-finance or loan provider (loans, merchant cash advance, invoice or asset finance). The model spots candidate payees; Python counts distinct names. Excludes the company's own bank charges, credit-card repayments, leasing and mortgages. |
| 4 | Overdue tax payments to HMRC | Flag only when a document shows explicit evidence: an overdue amount, a time-to-pay arrangement, or an HMRC late-payment penalty or interest. Evidence may come from the credit report, bank statements or accounts. Absence of an HMRC payment is not a flag. |
| 5 | Filed accounts more than 12 months old | Application date is later than accounts period end date plus 12 months. Exactly 12 months is not flagged. |
| 6 | Figures in the accounts don't match the bank statements | Compare latest-accounts revenue with annualised bank inflows (excluding identifiable transfers and loan drawdowns). Flag when they differ by more than 25% of accounts revenue. Skip with a note if the periods are too far apart to compare. |

## Contradiction (separate case, goes to senior review)
- An accounts-vs-bank mismatch under soft rule 6 counts as a contradiction.
- Two documents giving different company details (company name, registration number, address) also count.
- Tiny differences (punctuation, "Ltd" vs "Limited") are ignored.
