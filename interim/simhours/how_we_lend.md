# How We Lend — Zema Device Credit

Zema Device Credit (Addis Ababa) finances used/entry-level smartphones on 12-week instalment plans. Funded by short-term working capital with no remote device-lock/MDM, Zema caps terms at 12 weeks (vs. 12–15 month plans) to limit default risk and recycle cash faster.

## Core Numbers
- Originations: 25 new loans/day, 12,000 ETB avg principal (300,000 ETB/day disbursed)
- Payments: 1,150 ETB/week (1,000 principal + 150 fee; first due 7 days post-origination)
- Open book: 2,100 open loans; 13.65M ETB principal out on loan
- Daily collections: ~300 repayments/day (345,000 ETB/day expected)
- Normal arrears: 2.5%–3.5% of open loans (>24 hrs late; ~53–74 loans)

## Copies of What a Borrower Owes
| Copy | Owner | Refresh Rate | Max Lag |
|---|---|---|---|
| Core Loan Book | Engineering | Hourly (via Recon Worker) | 2 hrs |
| BunaPay Wallet Ledger | External (BunaPay) | Hourly CSV + webhooks | 90 min |
| Entoto Bank Statement | External (Entoto Bank) | Daily 07:00 EAT | 4 hrs |
| Recon Matched Queue | Engineering | Hourly | 2 hrs |
| Collections List | Collections | Nightly 02:00 EAT CSV | 24 hrs |
| Finance Ledger | Finance | Daily 10:00 EAT | 1 day |
| Owner's Health Dashboard | Owner | Daily 10:30 & 17:00 EAT (from Finance Ledger) | 12 hrs |
