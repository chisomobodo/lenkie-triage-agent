# Lenkie Triage: Confirmed Clarification Decisions

Source: user's answers in Lenkie_Clarification_Questions_Clickable.docx (answered 16 Nov 2026) and follow-up replies. These are the user's decisions, not confirmed by Lenkie unless stated. Brief = "Project Brief: AI Lead Triage for Lenkie".

## Scope and routing
1. Four outcomes: auto-decline, request more info, refer to standard review, refer to senior review (refer to underwriter is split into standard or senior).
2. Exactly one soft-rule flag (any of the six soft rules) with amount of £100,000 or less goes to standard review (per brief: everything else that passes hard rules goes to standard).
3. "Complex" is not separately defined: senior review only for amount over £100,000 or two or more soft flags.
4. Contradictory documents go to senior review. "Contradiction" covers BOTH an accounts-vs-bank mismatch (soft rule 6) AND two documents giving different company details. Contradiction is a separate case from the soft-flag count.
5. Red flags not covered by the policy are recorded only; routing unchanged.

## Hard rules
6. A failed hard rule means auto-decline, even if other documents are missing or unreadable (brief: request more info "unless a hard rule already fails on what you have").
7. Trading 12 months is measured from the Companies House incorporation date (typed in the notes box; no checkbox ticked).
8. Revenue (£150,000) uses the most recent accounts; a conflict with bank data means refer, not decline. Revenue of exactly £150,000 passes.
9. CCJ: both tests, decline if any single unsatisfied CCJ exceeds £5,000 OR the combined unsatisfied total exceeds £5,000. Exactly £5,000 passes. The rule covers CCJs against the company AND against its directors.
10. "Last 12 months" for CCJs uses the judgment date.
11. Directors: all current directors; one director with bankruptcy or disqualification in the last 6 years means decline.
12. Excluded sector is detected from the business description on the application form only. UPDATED 16 Nov 2026: decline only when the business itself operates in an excluded sector (gambling, weapons, adult entertainment, cryptocurrency trading). A business that merely serves or is related to such a sector (e.g. an accountancy firm with crypto-trader clients) is not declined. This replaces the earlier "decline once related" answer.
13. Average monthly balance = average of the three month-end balances.
14. Fewer than 3 months of bank statements means request more info; 3 months is the minimum.
15. Abridged accounts with no revenue line mean request more info.
16. Amount "above £100,000" means any figure greater than £100,000 (exactly £100,000 is not above).

## Soft rules, scores, confidence
17. Credit scores are information only; no effect on routing.
18. Soft-rule definitions (boundaries, lenders, HMRC evidence, 25% mismatch tolerance, 90-day window ending on the last statement date) were proposed by Claude and APPROVED by the user on 16 Nov 2026. See soft-rule-definitions-proposal.md.
19. Only one year of accounts means request more info, with no exception for young companies (follow-up reply).
20. "Accounts more than 12 months old" compares the accounts period end date with the application date.
21. Confidence combines document quality, evidence reliability and policy-rule clarity (both C and D were ticked; the comment says D).

## Documents, data, delivery
22. All five documents are mandatory: application form, Companies House record, accounts, bank statements, credit report.
23. Real public records, company-level data only, and synthetic data are all acceptable. Director names and details must be invented (no real personal data goes to Claude).
24. Bank statement and credit report formats are mixed, including scanned or poor-quality PDFs.
25. No provider limit; Claude will be used.
26. Demo accepts a folder or ZIP of the whole pack AND individual files.
27. The 2-3 page write-up is the only report.
28. Week 1: 35 packs, fixed application date 16 Nov 2026, an answer key and a one-page note on how cases were chosen (see week1-test-set-plan.md).

## Week 2 technical decisions (approved by the user, 16 Nov 2026: "approve all")
29. Extraction runs on the user's own Windows machine with their own API key in an environment variable (never pasted in chat).
30. Bank statements are extracted as transactions, with a running-balance check.
31. Development subset of six packs: ST01, ST03, DC09, RI04, SR02, DC03; full 35 only after meaningful changes.
32. Model tier: develop on Sonnet 5.5, then test Haiku 5.5 for cost.
33. RAG is used only as an automatic page finder for long documents (keyword scoring first, threshold and on/off switch in config, fallback to whole-document read, then to a human); never as the extractor. Tested on 3-4 real public Companies House accounts with and without the finder. The user's stated design goal: the system should be usable on real applications; claims are limited to synthetic plus public data.
34. LangGraph is used in Week 3 to orchestrate the steps (retries, branching, audit trail) after each step works as a plain function. Policy and routing stay plain Python with a config file. LangChain is not used. Full design: week2-extraction-design-proposal.md.

## Known consequences to mention in the write-up
- Young companies with one year of accounts will be stuck in request-more-info (a prior year cannot exist). Include such a pack in the test set.
- The sector rule needs the model to judge whether the business itself is in an excluded sector. Vague descriptions are the likeliest source of errors; test pack ST11 covers the "related but not in the sector" case.
- Assumption (not user-confirmed): a hard-rule failure rests on a readable, validated, cited figure; an unreadable document is not evidence of failure.
- Page-finder threshold value is a placeholder assumption, to be tuned; not from the brief.

## Still open
- What to do when a business description is genuinely ambiguous about an excluded sector (not yet decided).
