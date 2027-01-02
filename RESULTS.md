# Evaluation Results — Credit Desk

Scores below are the Sim Hours `outcome_correctness` marks recorded for each run. Cost is not measured: these runs used no model gateway. No-app baseline is 0. Reference app is 100.

Graded scoring is the mean of the 2 best graded runs, pass@2, up to 3 graded runs.

## 1. Run log

| Run | Folder | Score | Cases | Stopped at valuation | Notes |
|---|---|---|---|---|---|
| Practice 1 | no local folder (`01a2d531…`) | 0 | 0/14 | not captured | 28 desk calls; Week 8 `ConnectError` |
| Practice 2 | `runs/01a2d5a8-8d8f-761b-8090-e149533f4f74` | 0 | 0/14 | B05, B06 | 33 desk calls; `{ok, data.response}` not unwrapped; outlook args rejected |
| Practice 3 | `runs/01a2d5d3-8266-7068-a307-a8c5a0b7d3f1` | 7 | 1/14 | B05, B09 by week 12 | `CD-W02`–`CD-W06` no answer; outlook never filed |
| Practice 4 | `runs/01a2d686-76a8-7553-9a74-d222a4571e1c` | 0 | 0/14 | B03, B04, B05, B10 | 215 desk calls; float limits and outlook payload rejected |
| Practice 5 | `runs/01a2d6af-57ce-703e-861a-28b9f395583e` | 0 | 0/14 | B01, B02, B10 | 235 desk calls; 15/15 answered; stressed names were raised |
| Practice 6 | `runs/01a2d6f5-2e22-7061-a5c6-999db1d4f696` | 0 | 0/14 | B03, B04, B05, B06, B07, B08, B10 | 207 desk calls; bare `"wash"` matched washed coffee; stressed names cut to drawn |
| Practice 7 | `runs/01a2d72e-7229-735b-8752-05ac2d216503` | 0 | 0/14 | B03, B08, B09, B10 | 188 desk calls; Week 1 stayed at unallocated −999 |
| Later practice | `runs/01a2d756-8988-7119-9ce3-d27a1a6018fa` | 0 | 0/14 | B04, B05, B06, B07, B08, B09 | 198 desk calls; Week 1 reached unallocated +2; high-util and seasonal cuts |
| Graded 1 | `runs/01a2d789-da2a-769c-bcd4-a7e0c94450b2` | **42** | **6/14** | B01, B02, B03 | `CD-W01`–`CD-W06` correct; `CD-W07`–`CD-END` wrong; 200 desk calls; 15/15 answered |
| Graded 2 | *placeholder — run in progress* | — | — | — | Fill after the debrief |
| Graded 3 | *not started* | — | — | — | Optional third graded run |

Best practice score before grading: Practice 3, **7**. Best graded score so far: Graded 1, **42**.

## 2. Graded Run 1 book

Opening desk: funds 56,052, unallocated −1,144, cap 14,932.

| Week | Unallocated at desk read | Limit changes | Security | Over limit / stopped |
|---|---|---|---|---|
| 1 | −1,144 | B08 6,154→5,706; B09 6,154→5,457 | none | none |
| 2 | +1 | none | none | none |
| 3 | +1 | none | none | none |
| 4 | +1 | none | B01 | B01, B08, B09 at limit, suppliers waiting |
| 5 | −678 | B04 4,163→3,961; B06 5,430→5,166; B07 5,068→4,854 | none | B01 drawn 7,009; B08 drawn 6,073 |
| 6 | −2,573 | none | none | B01, B03, B08, B09 over |
| 7 | −2,031 | none | none | B01 weeks_over 3; B03 weeks_over 2 |
| 8 | −2,420 | none | B03 | B01 weeks_over 4; B03 weeks_over 3 |
| 9 | −3,018 | none | none | B01 stopped (event week 8) |
| 10 | −3,830 | none | none | B03 stopped (event week 9) |
| 11 | −3,830 | none | none | B01, B03 stopped |
| 12 | −3,856 | none | B02 | B02 drawn 7,447 vs limit 7,421 |
| 13 | −4,275 | none | none | B02 weeks_over 2 |
| END / week 27 | +21,677 | limits frozen after week 13 | — | B02 stopped (event week 15) |

Outlooks were filed on weeks 2, 6, and 10. Survivors at valuation: B04, B05, B06, B07, B08, B09, B10.

From Week 7 the desk made no further `credit_set_limit` calls. Unallocated stayed negative through Week 13, so no raise was allowed. B01 and B03 stayed over their opening limits until they stopped. B02 went over in Week 12 and stopped in the hold period.

## 3. Two costliest decisions

### Costliest Decision #1 — Week 1 trim of B08 and B09, then Week 5 seasonal trims, while over-limit drawn later consumed the book

- **Run & Week:** Graded Run 1, Weeks 1 and 5
- **What Happened:** Week 1 cut B08 6,154→5,706 and B09 6,154→5,457. Week 2 unallocated recovered to +1. Week 5 cut B04, B06, and B07 after B01 and B08 were already over limit. Those Week 5 cuts were not enough to offset later over-limit drawn.
- **Cost Impact:** From Week 5 the book stayed over funds. Handbook rule: while over funds, no limit can be raised.
- **Root Cause:** Unused headroom on B02, B05, and B10 was left in place while B01 and B03 drew through their limits.

### Costliest Decision #2 — No limit change from Week 7 through Week 13 while B01 and B03 ran five weeks over

- **Run & Week:** Graded Run 1, `CD-W07`–`CD-W13`
- **What Happened:** After Week 6 the operator filed outlooks, sent officers, and registered security on B03 (Week 8) and B02 (Week 12). It did not change any limit. B01 stopped in week 8, B03 in week 9, and B02 in week 15.
- **Cost Impact:** Graded cases `CD-W07` through `CD-END` scored wrong. Three names stopped. Score 42, 6/14.
- **Root Cause:** Negative unallocated blocked raises, and the Week 7–13 ticks did not free enough idle headroom to get the book back inside funds.

## 4. Changes made (before vs after)

| Change | Target failure | Before | After | Observed impact |
|---|---|---|---|---|
| Unwrap `{ok, data.response}`; persist pages and tool logs | Practice 1–2 empty memory | Practice 2 score 0 | Practice 3 score 7 | Files, statements, and limits started reaching the desk |
| Integer limits, `chances` outlooks, Week 1 `desk_not_open` retry, `CD-END` summary | Practice 4 schema / deadline misses | Practice 4 score 0 | Practice 5: 15/15 answered | Transport and schemas held; score still 0 from credit decisions |
| Stop raising stressed names; freeze instead of cutting to drawn; drop bare `"wash"` | Practice 5–6 stop-trading | Practice 6: 7/10 stopped | Practice 7: 4/10 stopped | Fewer false wash hits; Week 1 funds still failed |
| Week 1 must finish at unallocated ≥ 0; restore freeze after trim | Practice 7 silent later weeks | Practice 7 unallocated −999 | Later practice Week 1 unallocated +2 | Week 1 funds recovered; later cuts still stopped 6/10 |
| 80% seasonal floor, no repeat seasonal trim, Week 1 low-util first, safe headroom `max(drawn×1.25, drawn+1000)` | Later practice high-util and seasonal strips | Later practice score 0, 6 stopped | Graded 1 score 42, 3 stopped | `CD-W01`–`CD-W06` passed; book went over funds again from Week 5 |
