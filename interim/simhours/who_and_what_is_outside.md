# Who Runs It & What Is Outside

## People
- **Biruk (Owner):** Monitors portfolio health via Owner's Health Dashboard (10:30 & 17:00 EAT).
- **Tigist (Collections Lead):** Uses the 02:00 EAT Collections List CSV and SMS logs to chase late borrowers.
- **Hanna (Engineer):** Maintains Core Loan Book and Recon Worker pipelines.
- **Selam (Finance Manager):** Reconciles Entoto Bank Statement against Finance Ledger daily at 10:00 EAT, and compares Core Loan Book expected cash against Entoto Bank settled cash weekly by loan cohort.

## External Companies
- **EthioID Verify:** Runs ID checks per application (<30s turnaround).
- **BunaPay Wallet:** Collects payments, sends webhooks + hourly CSVs, and settles net cash daily.
- **Entoto Bank:** Posts bulk daily settlement from BunaPay at 07:00 EAT.

## Real-Lender Gaps (Outside Scenarios)
- **No automated two-way reversal API:** Scenarios cannot show instant automated refunds or wallet chargeback loops.
- **No credit bureau reporting:** Scenarios cannot show external credit-score contagion or cross-lender default visibility.
- **No device-lock / MDM integration:** Scenarios cannot show remote phone lockouts or wrongful-lock customer disputes.
- **No independent internal audit team:** Scenarios cannot show formal audit sign-offs or external regulatory inspections.
