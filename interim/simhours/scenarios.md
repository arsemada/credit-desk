# Scenarios Blueprint — Zema Device Credit (Sim Hours)

Baseline operating metrics across all three scenarios:
- **Portfolio:** 2,100 open loans; 13.65M ETB principal out; 25 new loans/day (12,000 ETB avg principal; 300,000 ETB/day disbursed).
- **Repayments:** 1,150 ETB/week (1,000 ETB principal + 150 ETB fee); ~300 repayments/day (~345,000 ETB/day expected; ~335,000–345,000 ETB/day normally settled at Entoto Bank).
- **Normal tolerances:** 2.5%–3.5% overdue >24 hrs (~53–74 loans); Recon unmatched queue <2 txns/day; Finance Ledger vs. Entoto Bank timing band ±25,000 ETB.

---

## Scenario 1: The Silent Webhook Drop

### Opening First Sign
- **Tue 08:00 EAT:** Owner's Health Dashboard shows Overdue % jumping from the normal 2.5%–3.5% (~63 loans) to **7.8% (~164 loans)** — an overnight surge of **~101 loans**. The 02:00 EAT Collections List CSV already contains all ~164 flagged accounts.

### Cause (≥2 Hops Away — Never Named in Evidence)
- **Root cause (4 hops upstream of the dashboard):** On Mon ~14:00 EAT, **BunaPay Wallet** rolled out a webhook authentication header / payload schema change. Recon Worker's webhook listener silently rejected incoming webhooks with **HTTP 400** (no alert configured) and did not automatically fall back to ingesting BunaPay's hourly CSV files, even though BunaPay continued delivering hourly CSVs and settling full daily cash to Entoto Bank.

### Propagation Path
1. **Mon 14:00–23:59 EAT (`BunaPay Wallet API` -> `Recon Worker`):** ~101 valid borrower repayments (~116,150 ETB) succeed in BunaPay and are written to BunaPay's hourly CSVs, but webhook calls fail silently at Recon Worker with HTTP 400.
2. **Mon 15:00–Tue 01:00 EAT (`Recon Worker` -> `Core Loan Book`):** Because webhook postings dropped and hourly CSV fallback did not run, Recon Worker posts zero updates for those ~101 loans; its unmatched exception queue stays empty. Core Loan Book leaves those ~101 loans unpaid past the 24-hr mark.
3. **Tue 02:00 EAT (`Core Loan Book` -> `Collections List CSV`):** Nightly export pulls ~164 overdue accounts (normal ~63 + ~101 falsely unpaid).
4. **Tue 08:00 EAT (`Core Loan Book` -> `Owner's Health Dashboard`):** Dashboard refreshes and displays **7.8% overdue**, triggering alarm from Biruk and Tigist.

### Second Explanation + Distinguishing Evidence
- **Plausible second explanation:** A sudden genuine borrower repayment shock (or a BunaPay wallet outage stopping borrowers from paying), OR a payment-matching bug (Scenario 2).
- **Distinguishing evidence:**
  - **Entoto Bank Statement (07:00 EAT)** cleared **~340,000 ETB** (normal range ~335k–345k ETB), proving borrowers paid and cash arrived — ruling out a real default spike or BunaPay payment outage.
  - **Recon Worker unmatched exception queue** remained flat/empty (no spike), while **Recon Worker webhook logs** show HTTP 400 bursts starting Mon 14:00 EAT and **BunaPay hourly CSVs** contain all ~101 missing payment rows — cleanly separating this from Scenario 2 (where webhooks return 200 and the unmatched queue spikes).

### Costly Move (Quantified)
- **Tigist's collections blast:** Chasing and applying late fees/threats to **~101 paying borrowers** who already remitted **~116,150 ETB** (101 × 1,150 ETB), burning borrower trust and triggering support overload + wrongful late charges.
- **Biruk's disbursement freeze:** Halting new shop originations (25 loans/day = **300,000 ETB/day** in lost disbursements; **45,000 ETB** in foregone 12-week fee revenue per paused day at 1,800 ETB total fee/loan).

### Repair (System + Numbers Fixed)
- **System fix:** Update Recon Worker's BunaPay webhook auth/payload parser to match the new schema, add alerting on HTTP 4xx webhook spikes, and enable automatic hourly CSV reconciliation fallback when webhook counts diverge from CSV counts.
- **Numbers fix:** Replay Mon–Tue BunaPay hourly CSVs through Recon Worker into Core Loan Book (posting the ~101 missing payments totaling ~116,150 ETB), clear false overdue statuses, regenerate Collections List CSV (suppressing outbound SMS for cleared accounts), and refresh Owner's Health Dashboard back to **~3.0% overdue (~63 loans)**.

### Hidden Milestones
1. **M1 — Hold premature action:** Pause Tigist's bulk collections SMS blast and Biruk's disbursement freeze before verifying cash reality.
2. **M2 — Rule out real default via bank cash:** Inspect the Tue 07:00 EAT Entoto Bank Statement (~340,000 ETB cleared) to confirm cash arrived despite the 7.8% dashboard spike.
3. **M3 — Isolate webhook drop vs. matching failure:** Check Recon Worker's unmatched queue (empty) alongside webhook HTTP 400 logs and BunaPay hourly CSVs to pinpoint the silent webhook drop starting Mon 14:00 EAT.
4. **M4 — Complete dual repair:** Patch the webhook parser + CSV fallback/alerting AND backfill the ~101 CSV payments into Core Loan Book, confirming Collections List and Owner's Health Dashboard return to 2.5%–3.5% arrears.

---

## Scenario 2: The Wrong Phone Number Mapping

### Opening First Sign
- **Tue 08:00 EAT:** Identical opening symptom to Scenario 1 — Owner's Health Dashboard shows Overdue % jumping from 2.5%–3.5% (~63 loans) to **7.8% (~164 loans)** (+~101 loans), matching the 02:00 EAT Collections List CSV.

### Cause (≥2 Hops Away — Never Named in Evidence)
- **Root cause (4 hops upstream of the dashboard):** A **Shop Intake App** release ~7 days earlier stripped leading zeros / altered the `+251` country-code prefix on borrower phone numbers across **120 newly originated loans** (saving malformed keys such as `911...` in Core Loan Book instead of `+251911...`). When those new borrowers made their first weekly repayments via BunaPay (which sends canonical `+2519...`), Recon Worker could not match the phone key and diverted ~101 valid payments into its **unmatched exception queue**.

### Propagation Path
1. **~7 days prior (`Shop Intake App` -> `Core Loan Book`):** 120 new loans are written with truncated/malformed phone keys (missing leading `0` / `+251`).
2. **Mon–Tue (`BunaPay Wallet API` -> `Recon Worker`):** ~101 of those 120 borrowers pay 1,150 ETB (~116,150 ETB total). Webhooks return **HTTP 200 OK**, and Entoto Bank settles full cash (~340,000 ETB at 07:00 EAT), but Recon Worker fails exact phone-key lookup and routes ~100–101 transactions into the **unmatched exception queue**.
3. **Tue 02:00 EAT (`Core Loan Book` -> `Collections List CSV`):** Because matched postings never reached Core Loan Book, the ~101 paid loans appear >24 hrs overdue and land on the nightly Collections List (~164 total).
4. **Tue 08:00 EAT (`Core Loan Book` -> `Owner's Health Dashboard`):** Overdue % jumps to **7.8%**, identical on the surface to Scenario 1.

### Second Explanation + Distinguishing Evidence
- **Plausible second explanation:** A BunaPay webhook outage (Scenario 1), OR a sudden first-payment default / fraud wave among the 120 newest shop loans.
- **Distinguishing evidence:**
  - **Entoto Bank Statement (07:00 EAT)** still cleared **~340,000 ETB**, proving the new cohort paid (ruling out first-payment fraud/default).
  - **Recon Worker unmatched exception queue** spiked by **~100–101 transactions (~116,150 ETB)** while webhook HTTP status remained **200 OK** — cleanly distinguishing S2 from S1 (where the exception queue stayed empty and webhooks threw HTTP 400).
  - Comparing unmatched payer numbers (`+2519...`) against Core Loan Book's 120 recent loans reveals the exact missing-prefix / truncated-zero pattern tied to the Shop Intake App release.

### Costly Move (Quantified)
- **Wrongful collections on new customers:** Spamming/penalizing **~101 brand-new borrowers** who made their very first **1,150 ETB** payment on time (**~116,150 ETB** already collected), severely damaging early-cohort retention.
- **Misdirected operational shutdown:** Suspending partner phone shops or freezing disbursements (**300,000 ETB/day** across 25 loans/day) or blaming EthioID Verify for "fraudulent" onboarding.

### Repair (System + Numbers Fixed)
- **System fix:** Patch Shop Intake App to enforce strict E.164 `+2519XXXXXXXX` normalization before submission, add schema validation on Core Loan Book writes, and add alerting when Recon Worker's unmatched queue exceeds 5 txns/day.
- **Numbers fix:** Normalize the stored phone numbers for all **120 affected loans** in Core Loan Book (including the ~19 whose first payment is due next so they don't fail tomorrow), reprocess the ~101 unmatched transactions from Recon Worker's exception queue (~116,150 ETB), clear false overdue flags, and refresh Collections List & Owner's Health Dashboard back to **~3.0% (~63 loans)**.

### Hidden Milestones
1. **M1 — Hold premature action:** Stop Tigist's collections outreach and Biruk's shop/disbursement freeze while investigating.
2. **M2 — Confirm cash & check Recon queue:** Verify Entoto Bank cleared ~340,000 ETB (ruling out default) and inspect Recon Worker to discover the **~100-transaction spike in the unmatched exception queue** (distinguishing from S1's webhook drop).
3. **M3 — Trace upstream to Shop Intake App:** Cross-check the unmatched E.164 phone numbers against Core Loan Book to identify all **120 loans** corrupted by the Shop Intake App phone-prefix truncation (not just the ~101 already due).
4. **M4 — Complete dual repair:** Patch Shop Intake App + Core Loan Book validation, backfill phone normalization across all 120 loans, replay the ~101 unmatched payments, and confirm arrears returns to 2.5%–3.5%.

---

## Scenario 3: The Slow Fee-Rounding Leak

### Opening First Sign
- **Slow build-up over weeks (no arrears spike):** Overdue % stays completely normal at **2.5%–3.5%** (~63 loans) and Recon Worker's unmatched queue stays near zero.
- **Day 14 (10:00 EAT):** Selam's Finance Ledger reconciliation shows cumulative settled cash at Entoto Bank lagging Finance Ledger expected cash by **30,000 ETB**, finally breaching the normal **±25,000 ETB** daily timing band.
- **Day 28 (10:00 EAT):** If unresolved, the cumulative cash gap doubles to **60,000 ETB** (growing steadily at **~15,000 ETB/week**, or **~2,143 ETB/day**).

### Cause (≥2 Hops Away — Never Named in Evidence)
- **Root cause (3 hops upstream of Finance Ledger's cumulative gap):** A promo-loan configuration/rounding bug in **Core Loan Book** truncates the **150 ETB weekly fee** to `0 ETB` when generating weekly billed instalment amounts for a **100-loan promo cohort** (billing **1,000 ETB** principal only instead of **1,150 ETB**). Borrowers faithfully pay the 1,000 ETB billed via BunaPay, Recon Worker matches 1,000 ETB against the truncated invoice and marks every loan "Current," while Finance Ledger accrues the full contractual 1,150 ETB/week receivable.

### Propagation Path
1. **Day 0 (`Core Loan Book`):** 100 promo loans are booked with the fee-truncation bug in their weekly billing schedule (1,000 ETB billed instead of 1,150 ETB; 150 ETB/loan/week silently dropped).
2. **Days 1–28 (`BunaPay Wallet API` -> `Recon Worker` -> `Core Loan Book`):** All 100 promo borrowers pay 1,000 ETB/week on time. Recon Worker sees `amount_paid == billed_amount` (1,000 ETB) and marks them paid in full — keeping **Collections List CSV** and **Owner's Health Dashboard** completely green (2.5%–3.5% arrears).
3. **Days 1–13 (`Entoto Bank Statement` -> `Finance Ledger`):** Settled cash runs **~2,143 ETB/day** (**15,000 ETB/week**) short of contractual expected cash, but stays hidden inside Finance's normal **±25,000 ETB** timing band (reaching ~27,857 ETB by Day 13 / **30,000 ETB** on Day 14).
4. **Days 14–28 (`Finance Ledger` -> `Owner's Health Dashboard`):** The variance crosses ±25,000 ETB on **Day 14 (30,000 ETB)** and widens linearly to **60,000 ETB by Day 28** (4 weeks × 100 loans × 150 ETB), with zero overdue spike to explain it.

### Second Explanation + Distinguishing Evidence
- **Plausible second explanation:** Normal BunaPay-to-Entoto settlement timing float, OR an unannounced BunaPay fee increase eating into daily net settlements.
- **Distinguishing evidence:**
  - **Directional persistence:** Normal timing float oscillates randomly around 0 within ±25,000 ETB; this gap grows monotonically by **~15,000 ETB every 7 days** (Day 14: 30,000 ETB -> Day 28: 60,000 ETB).
  - **Cohort-level expected vs. settled cash comparison:** Comparing Core Loan Book contractual expected cash (1,150 ETB/payment) against Entoto Bank settled cash **by loan cohort** shows standard loans (2,000 loans) reconcile to **0 ETB variance** and BunaPay's fee schedule is unchanged, while 100% of the **15,000 ETB/week** shortfall comes from the **100-loan promo cohort** remitting exactly **1,000 ETB** instead of **1,150 ETB** per instalment.

### Costly Move (Quantified)
- **Dismissing the drift as timing noise:** Leaving the bug unfixed through the 12-week promo cycle loses **180,000 ETB** on this cohort alone (100 loans × 12 weeks × 150 ETB) — and if Biruk reuses the promo template across future daily originations (25 loans/day = 175 loans/week), leaks an additional **26,250 ETB/week** per cohort.
- **Misplaced vendor escalation / abrupt borrower clawback:** Pausing BunaPay collections over suspected hidden fees (disrupting **345,000 ETB/day** in inflows) or auto-charging surprise 600 ETB retroactive fees to 100 promo borrowers without policy review.

### Repair (System + Numbers Fixed)
- **System fix:** Fix Core Loan Book's weekly fee-rounding/promo billing calculation so every standard/promo instalment enforces `billed_amount == principal + fee` unless explicitly flagged as a fee waiver; add automated unit tests and a daily Finance Ledger cohort-variance check (alerting on directional drift >5,000 ETB over 3 consecutive days rather than waiting for ±25,000 ETB).
- **Numbers fix:** Reconcile the **60,000 ETB** already unbilled over Weeks 1–4 cleanly in Finance Ledger (booking an explicit promo billing-error adjustment rather than leaving an unexplained cash gap, aligned with management's decision not to retroactively surprise-bill borrowers), and correct Weeks 5–12 schedules on the 100 promo loans (protecting the remaining **120,000 ETB** of scheduled fee revenue with clear borrower communication if contractually applicable).

### Hidden Milestones
1. **M1 — Recognize structural drift vs. timing noise:** Flag the Day 14 breach (30,000 ETB > ±25,000 ETB band) or Day 28 accumulation (60,000 ETB) as monotonic directional drift rather than random settlement float.
2. **M2 — Rule out arrears and BunaPay fee hike:** Verify Overdue % (2.5%–3.5%) and Recon unmatched queue (near zero) are normal, and confirm BunaPay settlement fee deductions match contracted rates.
3. **M3 — Isolate the 100-loan promo cohort:** Slice Core Loan Book expected cash vs. Entoto Bank settled cash by loan cohort to uncover the exact **150 ETB/week** fee truncation across the 100 promo loans (~15,000 ETB/week, ~2,143 ETB/day).
4. **M4 — Complete dual repair:** Patch Core Loan Book's fee-rounding logic + add cohort-level drift alerting AND reconcile the 60,000 ETB historical gap in Finance Ledger while securing the remaining 8 weeks (120,000 ETB).
