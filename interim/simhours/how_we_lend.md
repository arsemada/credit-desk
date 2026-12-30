# How We Lend — Zema Device Credit

Zema Device Credit (Addis Ababa) finances smartphones on 12-week instalment plans.

## Core Numbers
- Originations: 25 new loans/day, 12,000 ETB avg principal (300,000 ETB/day disbursed)
- Payments: 1,150 ETB/week per loan (1,000 ETB principal + 150 ETB fee)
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
| Owner's Health Dashboard | Owner | Daily 08:00 & 17:00 EAT | 12 hrs |
