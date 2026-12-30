# World Model — Zema Device Credit (The Lender That Lost Track)

## 1. System Components (9 Total)

Seven components hold a copy (or subset/rollup) of what borrowers owe or have paid; two (Shop Intake App and EthioID Verify) handle origination intake and verification only.

| # | Component | Owner | Holds Copy of What's Owed? | Normal Metrics | Unique Knowledge (Only Here) |
|---|---|---|---|---|---|
| 1 | **Shop Intake App** | Engineering (used by partner phone shops) | No | ~25 loan applications/day; 12,000 ETB avg principal; 300,000 ETB/day disbursed | Raw borrower form inputs (including phone-number formatting, promo tags, shop ID, app release version) before normalization or DB write. |
| 2 | **EthioID Verify** | External (EthioID Verify) | No | ~25–30 checks/day; <30s response time; high pass rate | National ID verification outcome, match confidence, and KYC audit timestamp per application. |
| 3 | **Core Loan Book** | Engineering (Hanna) | Yes (canonical internal loan balances & schedules) | 2,100 open loans; 13.65M ETB principal out; 1,150 ETB/wk schedule (1,000 principal + 150 fee); 2.5%–3.5% arrears (~53–74 loans) | Canonical borrower phone key on file, per-loan cohort/promo configuration, billed instalment formula, and internal paid/overdue status per loan. |
| 4 | **BunaPay Wallet API** | External (BunaPay Wallet) | Yes (`BunaPay Wallet Ledger`) | ~300 borrower payments/day (~345,000 ETB/day expected); webhooks <1 min + hourly CSV; 90 min max lag | Real-time wallet transaction log, exact E.164 payer phone number (`+251...`), webhook HTTP response codes (200 vs 400), and raw hourly CSV export contents. |
| 5 | **Entoto Bank Statement** | External (Entoto Bank) | Yes (settled cash total from BunaPay) | Daily bulk settlement at 07:00 EAT (~335,000–345,000 ETB/day cleared); 4 hrs max lag | Ground-truth settled birr actually deposited into Zema's bank account (net of BunaPay fees) and bank settlement reference IDs. |
| 6 | **Recon Worker** | Engineering (Hanna) | Yes (`Recon Matched Queue` + unmatched exception queue) | Processes ~300 txns/day hourly; 2 hrs max lag; near-zero unmatched exceptions (<2/day) | Webhook listener HTTP error logs, hourly CSV ingest job status, phone-matching logic, and the unmatched payment exception queue. |
| 7 | **Collections List CSV** | Collections (Tigist) | Yes (nightly overdue snapshot >24 hrs late) | Exported nightly at 02:00 EAT; 53–74 overdue loans (2.5%–3.5%); 24 hrs max lag | Exact list of borrowers queued for morning SMS/call outreach, delinquency aging snapshot at 02:00 EAT, and paired SMS delivery/reply logs. |
| 8 | **Finance Ledger** | Finance (Selam) | Yes (daily accounting receivables & cash recon) | Updated daily 10:00 EAT; normal expected-vs-settled cash timing band ±25,000 ETB; 1 day max lag | Contract-expected vs. bank-settled cash variance over time, cohort-level receivable accruals, and cumulative drift across days/weeks. |
| 9 | **Owner's Health Dashboard** | Owner (Biruk) | Yes (executive rollup of book & arrears) | Refreshed 08:00 & 17:00 EAT; 12 hrs max lag; shows 2,100 loans, 13.65M ETB out, 2.5%–3.5% overdue | High-level trend view combining Core Loan Book status and Finance Ledger summaries; hides raw exception queues and webhook/intake errors. |

---

## 2. Connections Between Components

| From | To | Payload | Frequency | Normal Max Lag |
|---|---|---|---|---|
| Shop Intake App | EthioID Verify | Borrower ID & application payload -> KYC pass/fail | Per application (~25–30/day) | <30 sec |
| Shop Intake App | Core Loan Book | Approved loan contract (borrower phone, 12,000 ETB avg principal, 12-wk schedule, promo code) | Per approved loan (~25/day) | <5 min |
| Borrower -> BunaPay Wallet API | Recon Worker (Webhook) | Real-time payment event (E.164 phone, amount, txn ID, timestamp) | Event-driven (~300/day) | 5 min (90 min SLA) |
| BunaPay Wallet API | Recon Worker (CSV) | Hourly settlement/payment CSV dump | Hourly | 90 min |
| BunaPay Wallet API | Entoto Bank Statement | Bulk net daily cash settlement transfer | Daily (posts 07:00 EAT) | 4 hrs |
| Recon Worker | Core Loan Book | Matched payment postings (updates loan balance & paid status) | Hourly | 2 hrs |
| Core Loan Book | Collections List CSV | Nightly export of loans >24 hrs past weekly due date | Daily 02:00 EAT | 24 hrs |
| Core Loan Book | Finance Ledger | Contract expected repayments, principal/fee accruals, and posted balances | Daily 10:00 EAT | 1 day |
| Entoto Bank Statement | Finance Ledger | Settled daily cash inflow for bank-to-book reconciliation | Daily 10:00 EAT | 1 day |
| Core Loan Book + Finance Ledger | Owner's Health Dashboard | Aggregated KPIs (open loans, principal out, overdue %, daily cash vs. expected) | Twice daily (08:00 & 17:00 EAT) | 12 hrs |

---

## 3. People & Their Wrong Beliefs

Each operator trusts the copy closest to their desk and carries a systematic blind spot that can turn a data/pipeline fault into a costly business mistake:

1. **Biruk (Owner) — reads Owner's Health Dashboard (08:00 & 17:00 EAT):**
   - *Wrong belief:* "If the Owner's Health Dashboard shows overdue % spiking, borrowers have genuinely stopped paying — so we must freeze new shop disbursements immediately to stop bleeding capital."
   - *Blind spot:* Assumes the dashboard reflects real cash behavior rather than a downstream rollup of Core Loan Book, which lags Recon Worker and misses Entoto Bank cash reality.

2. **Tigist (Collections Lead) — reads 02:00 EAT Collections List CSV & SMS logs:**
   - *Wrong belief:* "Everyone on the 02:00 EAT Collections List is genuinely >24 hours unpaid; if a borrower replies 'I already paid,' they are stalling."
   - *Blind spot:* Never checks Entoto Bank settlements or Recon Worker's unmatched queue before launching bulk penalty SMS blasts and collection calls, risking mass harassment of paying customers.

3. **Hanna (Engineer) — maintains Core Loan Book & Recon Worker:**
   - *Wrong belief:* "If Recon Worker's process is up and Core Loan Book writes aren't throwing 500 crashes, payments are flowing cleanly — and external partners like BunaPay don't break payloads without warning."
   - *Blind spot:* Trusts process uptime over end-to-end payment-count/amount parity; misses silent HTTP 400 webhook rejections, unmonitored unmatched-queue growth, and silent rounding/formatting bugs introduced by upstream app or promo configs.

4. **Selam (Finance Manager) — reconciles Entoto Bank Statement vs. Finance Ledger (10:00 EAT):**
   - *Wrong belief:* "As long as daily bank cash is within the normal ±25,000 ETB timing band and overdue % looks healthy, small discrepancies are just BunaPay settlement float that will self-correct."
   - *Blind spot:* Treats cumulative directional drift inside the ±25,000 ETB noise band as harmless timing jitter instead of segmenting expected vs. settled cash by loan cohort, letting slow structural leaks compound for weeks.
