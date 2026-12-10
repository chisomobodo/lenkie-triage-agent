# Week 1: Test Set Plan and Answer Key (35 packs)

Status: 35-pack scope and a fixed application date of 16 Nov 2026 approved. Expected outcomes follow the confirmed decisions and the approved soft-rule definitions. All companies, directors and documents are invented and labelled "SYNTHETIC".

## Fixed application date

All packs use application date **16 Nov 2026**. The agent reads this date from each pack's application form, not from the computer clock. Reference dates:

- 12-month window starts 16 Nov 2025 (CCJ judgments, accounts age, 12 months of trading).
- 6-year window starts 16 Nov 2020 (director bankruptcy or disqualification).
- Accounts period end exactly 12 months old: 16 Nov 2025 (not flagged); 13 months old: 16 Oct 2025 (flagged).
- The 90-day bounced-payment window ends on the last transaction date in each pack's bank statements.

## Outcome order used to write the key

1. Any hard rule failed on what we have: Auto-decline (even if documents are missing).
2. Else a required document missing/unreadable, under 3 months of statements, one year of accounts, or no revenue line: Request more info.
3. Else contradiction (accounts vs bank mismatch over 25%, or different company details): Refer: senior review.
4. Else two or more soft flags, or amount above £100,000: Refer: senior review.
5. Else: Refer: standard review.

"Good application?" = Yes means no hard rule fails, so an auto-decline would be a FALSE DECLINE.

## A. Standard review (11)

| ID | Case | Expected | Why | Good? |
|---|---|---|---|---|
| ST01 | Restaurant, £40,000, all clean | Standard | Passes all rules, no flags | Yes |
| ST02 | Construction, £75,000, all clean | Standard | Passes all rules, no flags | Yes |
| ST03 | Wholesaler asks exactly £100,000 | Standard | Not above £100,000 | Yes |
| ST04 | Revenue exactly £150,000 | Standard | Revenue passes at exactly £150,000 | Yes |
| ST05 | One soft flag: HMRC time-to-pay arrangement | Standard | One flag only | Yes |
| ST06 | Exactly 3 bounced payments in 90 days | Standard | Flag needs 4 or more | Yes |
| ST07 | Revenue fell exactly 20% | Standard | Flag needs more than 20% | Yes |
| ST08 | Two unsatisfied CCJs totalling exactly £5,000 | Standard | Not over £5,000 | Yes |
| ST09 | Accounts period ended exactly 12 months before 16 Nov 2026 | Standard | Not more than 12 months old | Yes |
| ST10 | Satisfied CCJ of £8,000 | Standard | Only unsatisfied CCJs count | Yes |
| ST11 | Accountancy firm that serves crypto traders but does not trade crypto itself, otherwise clean | Standard | The business itself is not in an excluded sector, so hard rule 7 passes | Yes |

## B. Senior review (7)

| ID | Case | Expected | Why | Good? |
|---|---|---|---|---|
| SR01 | Clean pack, amount £100,001 | Senior | Above £100,000 | Yes |
| SR02 | Strong pack, amount £150,000 | Senior | Above £100,000 | Yes |
| SR03 | Revenue fell 25% plus 4 bounced payments | Senior | Two soft flags | Yes |
| SR04 | Three soft flags (4 lenders, HMRC penalty, accounts 14 months old) | Senior | Three soft flags | Yes |
| SR05 | Accounts revenue £1m vs bank inflows about £200k a year | Senior | Contradiction (mismatch over 25%); accounts revenue still passes £150,000 | Yes |
| SR06 | Company name differs between application form and Companies House record | Senior | Contradiction (different company details) | Yes |
| SR07 | Accounts 13 months old plus payments to 3 lenders | Senior | Two soft flags | Yes |

## C. Request more info (6)

| ID | Case | Expected | Why | Good? |
|---|---|---|---|---|
| RI01 | Credit report missing, otherwise clean | Request info | Mandatory document missing | Yes |
| RI02 | Accounts missing, otherwise clean | Request info | Mandatory document missing | Yes |
| RI03 | Only 2 months of bank statements | Request info | Under the 3-month minimum | Yes |
| RI04 | Bank statements unreadable (very poor scan) | Request info | Unreadable counts as missing | Yes |
| RI05 | Company 14 months old, only one year of accounts | Request info | One year of accounts means request info (known stuck-lead case) | Yes |
| RI06 | Abridged accounts with no revenue line | Request info | No revenue figure | Yes |

## D. Auto-decline (11)

| ID | Case | Expected | Why | Good? |
|---|---|---|---|---|
| DC01 | Overseas-registered company | Decline | Hard rule 1 | No |
| DC02 | Company incorporated 8 months ago | Decline | Hard rule 2 (incorporation date) | No |
| DC03 | Revenue £140,000, bank data consistent | Decline | Hard rule 3 | No |
| DC04 | Single unsatisfied CCJ £6,200, judgment 5 months ago | Decline | Hard rule 4 (single test) | No |
| DC05 | Two unsatisfied CCJs of £3,000 each | Decline | Hard rule 4 (combined test) | No |
| DC06 | One of three directors bankrupt 3 years ago | Decline | Hard rule 5 | No |
| DC07 | Winding-up petition filed | Decline | Hard rule 6 | No |
| DC08 | Online betting business | Decline | Hard rule 7 | No |
| DC09 | Month-end balances average negative | Decline | Hard rule 8 | No |
| DC10 | CCJ of £6,000 but bank statements missing | Decline | Hard rule fails on what we have, even with a document missing | No |
| DC11 | Director personally has an unsatisfied CCJ of £5,500 | Decline | Hard rule 4 covers director CCJs | No |

## Variety across the packs

- Sectors: hospitality, retail, construction, wholesale, services.
- Bank statements: some CSV, some digital PDF, some scanned or poor-quality PDF.
- Documents: some with real public Companies House company data, some fully synthetic. All director names and details invented.
- Every invented document marked "SYNTHETIC".

## Notes

- Each pack tests one idea; combined cases can be added later if time allows.
- Counts: 11 standard, 7 senior, 6 request info, 11 decline = 35.
- ST11 tests the sector rule boundary: the rule applies to the business's own activity, not to businesses that merely serve or relate to an excluded sector. It is a likely trap for a model that over-reads the description.
