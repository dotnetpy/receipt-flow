# ADR-0006: Infrastructure layout and guardrails

- Status: proposed
- Date: 2026-12-18

## Context
Brief §11 requires Bicep, two isolated environments, and zero cost. Some free offers exist
once per subscription only: Cosmos DB free tier and Document Intelligence F0.

## Decision
- **Bicep, not Terraform.** No state file to host and protect, because Terraform state would
  hold secrets in plain text and need a paid backend. `what-if` is native. New Azure features
  (Flex Consumption, Cosmos throughput limits) reach Bicep on day one.
- **Three templates.** `shared.bicep` holds the once-per-subscription free resources,
  `env.bicep` deploys one per environment, and `budget.bicep` is subscription-scoped. Test and
  prod share the Cosmos account but use separate containers (`{env}-…`) and separate storage,
  Function Apps, bots and Odoo keys.
- **Secrets.** Azure-internal keys go into app settings via `listKeys()` at deployment time and
  never pass through GitHub. External secrets come from GitHub Environment secrets. There is no
  Key Vault, because its operations are billed.
- **Stop switch.** Budget alerts cannot call an Automation runbook without a webhook URI, and
  generating that URI in Bicep needs a deployment script, which runs a billed container. Instead
  a runbook runs on a 6-hour schedule (inside the 500 free job-minutes per month), compares the
  budget's current spend with its amount, and stops Function Apps tagged `budget-guard=true`.
  Cost data lags several hours anyway, so reaction time is about the same.
- **Raw file retention.** Raw files are deleted by age (90 days by default) rather than "N days
  after posting". By then the file is attached to the Odoo bill, and age-based rules need no
  blob index tags.

## Consequences
- Still to check with the first `what-if` (phase 4):
  - that Flex Consumption accepts Python 3.13 and 512 MB instances in the chosen region;
  - that the `ms:DailyAnomalyByResourceGroup` view is accepted.
  Both are parameters, so either can fall back without redesign.
- Restarting after the stop switch fires is manual, by design.
