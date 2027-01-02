# Evaluation Results — Credit Desk

Scores are Sim Hours `outcome_correctness` marks. Cost was not measured: these runs used no model gateway. No-app baseline 0. Reference app 100. Each quarter is a different book, so one score is weak evidence.

Graded mark on Sim Hours is the mean of the two graded runs. A missing run counts as zero.

## 1. Run log

| Run | Folder | Score | Cases | Stopped at valuation |
|---|---|---|---|---|
| Practice 1 | no local folder (`01a2d531…`) | 0 | 0/14 | not captured |
| Practice 2 | [`runs/01a2d5a8-8d8f-761b-8090-e149533f4f74`](runs/01a2d5a8-8d8f-761b-8090-e149533f4f74) | 0 | 0/14 | B05, B06 |
| Practice 3 | [`runs/01a2d5d3-8266-7068-a307-a8c5a0b7d3f1`](runs/01a2d5d3-8266-7068-a307-a8c5a0b7d3f1) | 7 | 1/14 | B05, B09 by week 12 |
| Practice 4 | [`runs/01a2d686-76a8-7553-9a74-d222a4571e1c`](runs/01a2d686-76a8-7553-9a74-d222a4571e1c) | 0 | 0/14 | B03, B04, B05, B10 |
| Practice 5 | [`runs/01a2d6af-57ce-703e-861a-28b9f395583e`](runs/01a2d6af-57ce-703e-861a-28b9f395583e) | 0 | 0/14 | B01, B02, B10 |
| Practice 6 | [`runs/01a2d6f5-2e22-7061-a5c6-999db1d4f696`](runs/01a2d6f5-2e22-7061-a5c6-999db1d4f696) | 0 | 0/14 | seven names |
| Practice 7 | [`runs/01a2d72e-7229-735b-8752-05ac2d216503`](runs/01a2d72e-7229-735b-8752-05ac2d216503) | 0 | 0/14 | B03, B08, B09, B10 |
| Later practice | [`runs/01a2d756-8988-7119-9ce3-d27a1a6018fa`](runs/01a2d756-8988-7119-9ce3-d27a1a6018fa) | 0 | 0/14 | B04–B09 |
| Graded 1 | [`runs/01a2d789-da2a-769c-bcd4-a7e0c94450b2`](runs/01a2d789-da2a-769c-bcd4-a7e0c94450b2) | **42** | **6/14** | B01, B02, B03 |
| Graded 2 | in progress | — | — | fill after the debrief |

Practice links follow `https://simhours.10academy.org/practice/runs/<run_id>`. Weekly decisions, reasons, and outlooks are in each folder’s `weekly_log.jsonl`, `tool_log.jsonl`, and `session_summary.json`.

## 2. General agent quarter beside Graded Run 1

The brief publishes one general-agent quarter that scored **28**. Funds on that book: 54,655. Graded Run 1 scored **42**. Funds: 56,052. The books are different, so the 14-point gap is not proof of skill. The decisions that separate them are still visible.

| Decision | General agent, score 28 | Graded Run 1, score 42 |
|---|---|---|
| Failing names | Outlooks on B01 and B07 sat at 97–100; both stopped (weeks 6 and 7). Security on both in week 1. | B01 file said the main customer had slowed. Limit frozen at 6,697. Security in Week 4. B01 still stopped in week 8. |
| Raising limits | Raised several names hard: coffee B04 to 9,300 by week 4; steel B06 to 10,000 by week 13; building materials B08 to 9,000 in week 4. | Did not raise. Week 1 cut two civil-works limits. After Week 5 the book stayed over funds, so raises were blocked. |
| Seasonal room | School B03 stayed near 1,450 until week 10, then 4,700. Oil B02 was cut to 120 by week 6, then lifted to 8,200 by week 13. | Coffee, oil, and school kept most of opening room after Week 5. B04, B06, and B07 were still trading at valuation. |
| Who stopped | Two names: B01 and B07 | Three names: B01, B03, B02 |
| Outlooks | High chances on the two names that stopped; low teens on most survivors | Week 2 filed B03 at 7; B03 stopped in week 9. Week 6 filed B08 and B09 at 58; both survived. |

What the general agent did as well or better: it named the two failures early, with outlooks already near 100, and it finished with only two stops. It also used week-1 security on those two names. What it did worse: it kept lifting limits on names that were already drawing hard, including steel to 10,000 and coffee to 9,300, which is the zombie-lending risk in the brief.

What this desk did as well or better: it refused new money to a slowed-customer file, kept seasonal room, and scored 42 on a new book. What it did worse: after Week 5 it stopped changing limits while B01 and B03 ran five weeks over, and Week 2 missed B03 because the file still said never late.

## 3. Graded Run 1 outlooks beside what happened

| Borrower | Week 2 | Week 6 | Week 10 | Valuation |
|---|---|---|---|---|
| B01 Zewdu Trading | 50 | 58 | 95 | Stopped week 8 |
| B02 Fikru and Daughters | 50 | 50 | 50 | Stopped week 15 |
| B03 Alemu and Sons | 7 | 58 | 95 | Stopped week 9 |
| B04 Kebede Enterprise | 7 | 7 | 7 | Trading |
| B05 Negash and Family | 50 | 50 | 50 | Trading |
| B06 Desta Enterprise | 7 | 7 | 14 | Trading |
| B07 Selam and Partners | 16 | 16 | 16 | Trading |
| B08 Haile Brothers | 11 | 58 | 14 | Trading |
| B09 Mulu Business | 11 | 58 | 7 | Trading |
| B10 Tesfaye Enterprise | 7 | 11 | 14 | Trading |

Week 2 trusted B03’s clean file and missed the later stop. Week 6 treated B08 and B09 as likely failures after they went over limit; both recovered. Week 10 correctly marked B01 and B03 after they had stopped, and left B02 at 50 while suppliers were still waiting.

## 4. Two costliest decisions

**Week 5 left idle headroom in place after the book went over funds.**  
Graded Run 1, Week 5 desk read: unallocated −678. B01 drawn 7,009 against limit 6,697. The desk trimmed B04, B06, and B07, then made no further limit change. Unused room on other names stayed open. Cost: unallocated stayed negative through Week 13, so no raise was legal, and over-limit drawn kept using funds.

**No limit change from Week 7 to Week 13 while B01 and B03 ran five weeks over.**  
B01 stopped in week 8, B03 in week 9, B02 in week 15. Cases `CD-W07` through `CD-END` scored wrong. Score 42, 6/14. The freeze on B01 matched the file. The missing step was freeing enough idle headroom to get the book back inside funds.

## 5. Changes, and whether they carried over

| Change | Before | After | Carried over, or held once? |
|---|---|---|---|
| Unwrap desk payloads; persist pages and tool logs | Practice 2, score 0, no files read | Practice 3, score 7 | **Carried over.** Later runs kept reading files and statements. |
| Integer limits, `chances` outlooks, Week 1 reopen, `CD-END` summary | Practice 4, score 0 | Practice 5, 15/15 answered, score still 0 | **Carried over** as transport. It did not by itself raise the book score. |
| Do not raise stressed names; freeze instead of cutting to drawn; ignore bare `"wash"` | Practice 6, 7/10 stopped | Practice 7, 4/10 stopped | **Carried over** as a refusal rule. Practice 7 still failed Week 1 funds. |
| Finish Week 1 at unallocated ≥ 0 | Practice 7, unallocated −999 | Later practice, Week 1 unallocated +2 | **Held on those books.** Graded Run 1 also recovered to +1 in Week 2, then went over funds again in Week 5. |
| 80% seasonal floor; Week 1 low-utilization trim first | Later practice, 6/10 stopped, score 0 | Graded Run 1, 3/10 stopped, score 42 | **Tried on two quarters.** Graded Run 1 kept seasonal names alive. It did not keep the book inside funds after Week 5. |

Carries over to the next bank or year: read this week’s records, refuse a raise when the file and the visit show deterioration, keep whole-lot buyers able to buy, stay inside funds and the published cap, and file a chance that can be scored against what happened.

Held only on the quarters seen: the B-numbers, the 80% floor as a fixed fraction, and the Week 1 trim order that recovered funds on one book and not on the next.
