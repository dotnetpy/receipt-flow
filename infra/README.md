# infra

Bicep templates. Nothing here is deployed automatically: every deployment starts with
`what-if`, and nothing is created until it is approved (brief §11).

| Template | Scope | Contents |
|---|---|---|
| `shared.bicep` | shared resource group | Cosmos DB **free tier** account + database (1000 RU/s shared), Document Intelligence **F0** |
| `env.bicep` | one resource group per environment | Storage (LRS, lifecycle rules), Log Analytics (daily cap) + Application Insights, **Flex Consumption** plan + Function App, the environment's Cosmos containers |
| `budget.bicep` | subscription | Monthly budget + alerts, action group, Automation runbook that stops Function Apps, cost anomaly alert |

## Cost guardrails

| Resource | Guardrail |
|---|---|
| Cosmos DB | `enableFreeTier`, single region, provisioned (not serverless), shared database throughput 1000 RU/s, **account `totalThroughputLimit` = 1000**, periodic backup |
| Functions | Flex Consumption, no always-ready instances, 512 MB instances, `maximumInstanceCount` = 40 (the lowest allowed) |
| Logs | Log Analytics `dailyQuotaGb` = 0.1 (about 3 GB/month, under the 5 GB free), 30-day retention, App Insights sampling (50% plus `host.json`) |
| Storage | Standard LRS; lifecycle deletes `raw/` after 90 days and `reports/` after 180 days |
| Document Intelligence | F0 only (one per subscription, shared by test and prod) |
| Budget | €1/month by default; email at 50/80/100% actual and 100% forecasted |
| Stop switch | An Automation runbook (PowerShell 7.2, managed identity) runs every 6 hours (about 60 job-minutes a month, inside the 500 free) and stops every Function App tagged `budget-guard=true` once the budget is spent |
| Anomalies | Cost Management `InsightAlert` (daily anomaly e-mail) |

Secrets: Azure-internal keys (Cosmos, Storage, Document Intelligence) are read by Bicep
(`listKeys`) straight into app settings. External secrets (Telegram, Odoo, Gemini) come from
GitHub Environment secrets through `externalSettings`. No Key Vault: it is billed per operation (ADR-0006).

## Deploying (phase 4, with approval)

```bash
# 1. shared resources (once per subscription)
az deployment group what-if -g <shared-rg> -f infra/shared.bicep
# 2. each environment
cp infra/params/test.example.bicepparam infra/params/test.bicepparam   # gitignored, fill in
az deployment group what-if -g <test-rg> -p infra/params/test.bicepparam
# 3. budget and stop switch
az deployment sub what-if -l westeurope -p infra/params/budget.bicepparam
```

Validate locally: `bicep build infra/*.bicep` (CI does the same).
