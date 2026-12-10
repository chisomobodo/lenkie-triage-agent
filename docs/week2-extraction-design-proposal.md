# Week 2: Extraction Design (APPROVED by the user on 16 Nov 2026)

Everything below is a [Recommendation] unless marked [Brief]. Brief for Week 2: "Get the agent to pull the key figures out of each document reliably. Deliverable: extracted figures for every pack, with an accuracy check against your answer key." Brief tips: start with bank statements; ask for structured JSON with a fixed schema and validate it; reject and retry what doesn't fit; make the extraction quote the document and page.

## 1. What to extract (only what the confirmed rules need)
- Application form: company name, company number, application date, amount requested, business description (purpose and submitter are optional).
- Companies House record: company name, number, legal form, registered in, status, incorporation date, directors.
- Accounts: accounts type (full, abridged, management), period start and end, turnover (current and prior), profit before tax, bank loans due within and after one year, total borrowings (computed, not trusted from a note).
- Bank statements: transactions (date, description, in, out, balance, page), then computed in Python: month-end balances, monthly inflows, bounced payments, distinct lenders, HMRC items, last transaction date, months covered.
- Credit report: company score, director scores, each CCJ (amount, status, judgment date, registered date, against whom), director bankruptcy or disqualification results, defaults.

## 2. Evidence format (traceability)
Every extracted value is stored as: value, source file, page, short quote from the document, and a confidence label set by validation checks (not by the model's own say-so). Missing or unreadable data is recorded as "missing" or "unreadable", never guessed.

## 3. Pipeline (approved)
| Step | Tool | Job |
|---|---|---|
| Intake | Python | Check which of the 5 documents are present; tag the type |
| Page finder | Keyword scoring (RAG-style), long documents only | Pick the likely pages |
| Extraction | LLM | Read whole pages; return JSON with value, file, page, quote |
| Validation | Python + Pydantic | Check schema and arithmetic; retry if invalid |
| Policy and routing | Python + config file | Apply rules and outcome order (Week 3) |
| Summary and red flags | LLM | 30-second summary, extra red flags (Week 3) |
| Output and audit | Python | Store inputs, outputs, policy version (Week 3) |

Per-document detail:
1. Identify the document type (file name when reliable, otherwise model classification).
2. CSV files are parsed by plain Python (no model).
3. Validate with code: schema, types, dates, ranges. Reject and retry a small fixed number of times, then mark as failed.
4. Cross-check with arithmetic. Bank statements: running balance must reconcile line by line. Accounts: balance sheet and profit and loss must add up.
5. Compute figures in Python from validated data.
6. Any failed check lowers confidence and later routes the pack to a human (never to a decline).

## 4. Bank statements first (brief's suggestion)
Extract transactions rather than only summary figures, because the running-balance check then proves the extraction right or wrong. Cost: more output per statement. Test on a few packs before running all.

## 5. RAG (approved role: page finder only)
- The decision to include RAG is the user's exploration choice, not a brief requirement.
- RAG is NOT the extractor. It only chooses which pages to read; the model reads whole pages so page citations stay exact.
- Runs automatically when a document has more pages than a threshold in the config file (e.g. page_finder_min_pages; placeholder value, to be tuned, not from the brief). No UI toggle. A developer setting page_finder_enabled allows the with/without comparison.
- Method: page text (OCR first for scans), a per-document-type list of field signal words in config, keyword scoring (BM25-style) first; embeddings only if testing shows missed pages. Top pages per field plus neighbouring pages.
- Fallback: if nothing scores above the minimum or a required field comes back missing, read the whole document; if still missing, record as missing and refer to a human. Pages used are logged for the audit trail.
- Not used on the 35 synthetic packs (documents are 1-7 pages). Tested on 3-4 real public Companies House filed accounts (company-level public data; directors redacted or invented), with and without the finder; report honestly.

## 6. LangGraph (approved role: Week 3 orchestration)
- Each step is first built and tested as a plain Python function.
- Week 3: wire the steps as a graph for retries, branching (valid, retry, unreadable to Request more info) and a replayable audit trail. If it adds no value, say so in the write-up.
- LangChain is not needed.

## 7. Accuracy check against the answer key
- Compare each extracted field with data/extraction_truth/<pack>_<doc>.json.
- Report field-level accuracy per document type and per quality (CSV, digital PDF, scanned), and citation page accuracy.
- Special cases: RI04 (unreadable) must come back "unreadable", not invented numbers. DC09 (negative balances on a scan) must keep the minus signs. Accounts with and without the borrowings total note.
- List every error with its cause, for the write-up.

## 8. Practical points
- Extraction runs on the user's Windows machine with their own API key in an environment variable (never pasted in chat). Code, validation and scoring logic are tested without the API, and clearly labelled when not run against the API.
- Develop on six packs first: ST01, ST03, DC09, RI04, SR02, DC03. Run all 35 only after changes that matter (brief: budget API spend). Measure token use on the subset first.
- Model: develop on Sonnet 5.5, then test Haiku 5.5 for cost.

## 9. Decisions (all approved 16 Nov 2026)
1. Run extraction on the user's own computer with their own API key.
2. Extract bank transactions with the running-balance check.
3. Six-pack development subset: ST01, ST03, DC09, RI04, SR02, DC03.
4. Develop on Sonnet 5.5, then test Haiku 5.5.
5. RAG as automatic page finder only (long documents), LangGraph in Week 3, plain Python for policy and routing.

## 10. Honest limits for the write-up
- Synthetic packs plus a few public real accounts do not prove performance on real applicant data.
- Self-built test set: risk of overfitting.
- OCR quality on scans is a known weak point, and also limits the page finder.
- Keyword scoring can be fooled by pages that mention a term without giving the figure.
