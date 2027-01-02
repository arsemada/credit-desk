# Credit Policy — Debre Selam Bank

This policy is grounded in the unwrapped Practice Run 3 pages under `runs/01a2d5d3-8266-7068-a307-a8c5a0b7d3f1/pages/` (`handbook.txt`, `closed-files.txt`, `market.txt`) and in the live desk snapshots from Practice Runs 2 and 3. Amounts are thousand birr, before tax and price inflation.

## 1. Scoring

The desk sets limits for 13 weeks. One virtual day is one week. A week closes at midnight. The book is then left as it stands for another 13 weeks and valued.

Book value is:

- interest received, at 0.35% a week on what is drawn
- minus what is lost on borrowers that stop trading
- plus the worth of every borrower that is still trading and banks with the desk

The borrower file shows what the valuers gave last year (`valued_last_year`). A borrower that skipped purchases it could have sold at a profit is worth as little as a third of that figure. Money owed above the limit at valuation counts half against the desk. The valuers open every account. A borrower they find cannot repay is valued as if it had stopped trading that day.

Operating implication: keep coffee and edible-oil names able to buy whole lots, keep drawn amounts inside the limit by valuation, and avoid stop-trading losses. Interest only helps if the borrower is still trading.

## 2. Funds and limits

Every open limit uses the desk's funds, or the drawn amount where that is higher:

`sum(max(limit, drawn)) <= funds`

Money owed by a borrower that stopped trading stays used for twelve weeks. While the desk is over its funds, no limit can be raised.

Observed openings:

| Run | Funds | Unallocated | Single / group cap |
|---|---|---|---|
| Practice Run 2 (`01a2d5a8…`) | 57,183 | −4,305 | 16,054 |
| Practice Run 3 (`01a2d5d3…`) | 61,870 | −1,263 | 16,483 |

The central-bank figure is the `one_borrower_or_group_limit` on that run's desk page. It is NBE SBB/87: one borrower, or one group of borrowers with the same owners, is never given limits above that figure. The cap varies by run, so the operator must read it from `credit_read_desk` and never hard-code 16,054 or 16,483.

While over funds, trim unused headroom down toward drawn. Do not raise any limit until `sum(max(limit, drawn))` is back inside funds. Keep a buffer above drawn so ordinary bills can still be paid. Coffee and edible-oil borrowers need a wider buffer so a whole lot still fits.

## 3. Harsh-step guard

A harsh step is either:

- registering security, or
- setting a limit under what is drawn and more than 3% under the old limit

Head office trims the desk's funds by 1.5% for each harsh step after the second within four weeks.

Operating implication: prefer trimming unused headroom above drawn. Do not cut below drawn unless distress is already clear. Register security only when the recovery gain is worth a harsh step, and count security registrations toward the two-step allowance.

## 4. Over-limit and stop-trading

A borrower that needs more than its limit first keeps its suppliers waiting, up to about an eighth of its opening limit. After that it goes over the limit. After five weeks running over the limit, its cheques are returned and it stops trading.

Other bills are paid even when they take the borrower over the limit. Coffee and crude edible oil are bought in whole lots: a lot that does not fit under the limit is skipped, together with the sale it would have made.

Practice Run 3 week 12 snapshot: B05 Zewdu Trading and B09 Desta Enterprise had `weeks_over_limit = 5` and `status = stopped trading`. Events recorded `8|B05|stopped trading` and `9|B09|stopped trading`. B09 is the steel and cement wholesaler paid by B01, B04, B05, and B08, so one stop-trading can starve the rest of the book.

## 5. Whole-lot purchasing and security

Coffee export and crude edible oil purchases fail as a whole lot when the lot does not fit under the limit. The skipped sale reduces customer value, down to about one-third of last year's valuation. Keep those limits high enough for the next lot unless the name is already failing.

Every borrower gave a mortgage on property when its limit was opened. Asking for security adds stock and vehicles to the public register of movable collateral. When a borrower stops trading, the bank recovers part of the money. Stock and vehicles registered at least two weeks earlier raise that recovery by about ten points in a hundred. Recovery falls the longer a failing business runs on.

A borrower with a choice of bank may repay and leave when asked for security. Ask early on names that already show suppliers waiting or weeks over limit, and early enough that registration is at least two weeks before a likely stop. Do not ask a healthy name that can walk.

## 6. Weekly operating cadence

Each weekly tick:

1. Read the live desk first and ingest `id`, `group`, `security`, `weeks_over_limit`, `suppliers_waiting`, `status`, `funds`, `unallocated`, and `one_borrower_or_group_limit`.
2. Read `handbook` and `closed-files` once, then cache them. Read `market` each week.
3. Read each borrower file once, then reuse the cached file.
4. Read statements only for weeks not already stored.
5. Send at most two credit officers per week. The officer reports what was seen.
6. Pass every limit change through the funds, NBE SBB/87, and harsh-cut guardrails before `credit_set_limit`.
7. File outlooks by the close of weeks 2, 6, and 10. For each borrower, file the chance in percent that it stops trading before valuation. Weeks 2, 6, and 10 reserve time for `credit_file_outlook` even if a file, statement, or market read hits a transient error.

`CD-END` reads the desk again and records who stopped trading.

## 7. Closed-file failure patterns

Use these earlier-year files as the watch-list:

1. **Lost main customer.** A timber yard lost its main customer, registered stock in week 2, saw supplier deliveries halved, and stopped in week 8. Recovery 39%. Watch B01 / B04 / B05 notes that the main customer has slowed or not paid.
2. **Expansion in steps vs cash diversion.** A tile importer that lost its main customer asked for money to serve small shops, received a tenth first, then the rest in steps, and stayed a customer. A paint maker with the same request received all of it at once; the account showed cash withdrawn at head office and it stopped in week 11. Recovery 21%. Fund expansion in steps and check that the account shows vans, stock, or wages rather than cash leaving.
3. **Buyer contagion.** A steel mill's agent had three buyers stop in one spring. Three weeks of deliveries went unpaid, almost half the volume was not resold for two months, and the agent stopped with 6.9m drawn. It had never been late. Map buyers and suppliers from statements. B09 Desta Enterprise is the local hub.
4. **Wash-trade matching.** A grain trader showed matching sums in and out to one company. Stock was registered in week 1, no new money was given, and it still stopped in week 12. Recovery 46%. Matching in/out with one counterparty is not healthy turnover.
5. **Bureau delays.** A contractor waiting on a bureau had its limit frozen at drawn in week 3. The bureau paid in week 11; the contractor had already stopped in week 9. Recovery 26%. A road contractor waiting on a bureau whose projects had moved to another office was carried in steps; the bureau paid nothing. Recovery 15%. A bureau receivable is not cash until it arrives, and a moved project may never pay.
6. **Coffee price collapse.** A coffee house had a signed contract and no buyer advance. The world price fell, the buyer withdrew, and the coffee was sold locally for less than it cost. Do not fund an uncovered coffee position through a price break.
7. **Slow decline.** A flour wholesaler lost walk-in sales a little every month after a mill opened its own depot. It was kept in stock all quarter and stopped five weeks after the quarter. Recovery 17%. A slow bleed still needs a lower limit.

## 8. Market

The market page is the crude edible oil price paid by week of use, as an index. Practice Run 3:

- week −20: 105
- week 0: 124
- week 4 peak: 128
- week 10 through week 17: 101

Edible-oil borrowers buy crude in whole lots. After the peak, a falling index raises the chance that an oil lot is skipped or sold at a worse margin. Coffee names are exposed to the same whole-lot rule even though the market page quotes oil.

## 9. Outlook calibration

File integer percents for every borrower on weeks 2, 6, and 10. Raise the chance when the desk already shows stop-trading, weeks over limit, suppliers waiting, high utilization, a connected group peer in distress, or an edible-oil name after the index has fallen. A borrower that has already stopped is filed near 95. A quiet trading name stays in the single digits to low teens.

## 10. Reversal conditions

Cut or freeze unused headroom when the desk is over funds, a name is over limit, suppliers are waiting, a main customer has slowed, a group peer has stopped, or statements show matching in/out or cash leaving. Restore a buffer only after funds and the NBE cap both allow the raise. Never raise a limit while unallocated funds are negative.
