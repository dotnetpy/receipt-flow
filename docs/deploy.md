# Deploy

The order is: shared resources and budget (once, from a terminal), then each environment
(GitHub Actions, manual). Every step starts with `what-if`, and nothing is created without
approval (brief §11).

## 0. Prerequisites
- An Azure subscription, and `az` CLI ≥ 2.60 logged in (`az login`).
- A location: `italynorth` (Milan) is the default. `westeurope` refused new customers for
  new subscriptions in 2026-12. On Free Trial and Student subscriptions, the Automation
  account (the budget stop switch) can only use a few regions, so it goes to `northeurope`
  (`automationLocation`). Resource group locations only hold metadata.
- Resource groups (names are yours; keep them out of tracked files):
  ```bash
  az group create -n <shared-rg> -l italynorth
  az group create -n <test-rg>   -l italynorth
  az group create -n <prod-rg>   -l italynorth
  ```

## 1. Shared resources and budget (once)
```bash
az deployment group what-if -g <shared-rg> -f infra/shared.bicep
az deployment group create  -g <shared-rg> -f infra/shared.bicep   # after approval

cp infra/params/budget.example.bicepparam infra/params/budget.bicepparam   # gitignored
az deployment sub what-if -l italynorth -p infra/params/budget.bicepparam
az deployment sub create  -l italynorth -p infra/params/budget.bicepparam  # after approval
```
Note the outputs `cosmosAccountName` and `docintelName`: they become GitHub variables.

## 2. GitHub → Azure login without secrets (OIDC)
One Entra app per repository, with one federated credential per GitHub Environment:
```bash
app_id=$(az ad app create --display-name receipt-flow-deploy --query appId -o tsv)
az ad sp create --id "$app_id"
for env in test prod; do
  az ad app federated-credential create --id "$app_id" --parameters "{
    \"name\": \"github-$env\",
    \"issuer\": \"https://token.actions.githubusercontent.com\",
    \"subject\": \"repo:<owner>/<repo>:environment:$env\",
    \"audiences\": [\"api://AzureADTokenExchange\"]
  }"
done
```
Least-privilege roles:

| Scope | Role | Why |
|---|---|---|
| `<test-rg>`, `<prod-rg>` | Contributor | Function App, storage, logs |
| `<test-rg>`, `<prod-rg>` | Role Based Access Control Administrator | The Function App's access to its storage (`env.bicep`) |
| `<shared-rg>` | Contributor | The environment's Cosmos containers; reading the Cosmos and Document Intelligence keys |

```bash
sub=$(az account show --query id -o tsv)
for rg in <test-rg> <prod-rg> <shared-rg>; do
  az role assignment create --assignee "$app_id" --role Contributor \
    --scope "/subscriptions/$sub/resourceGroups/$rg"
done
for rg in <test-rg> <prod-rg>; do
  az role assignment create --assignee "$app_id" \
    --role "Role Based Access Control Administrator" \
    --scope "/subscriptions/$sub/resourceGroups/$rg"
done
```

## 3. GitHub Environments
Create `test` and `prod` (*Settings → Environments*). Set required reviewers on `prod`.

| Kind | Name | Value |
|---|---|---|
| variable | `AZURE_CLIENT_ID` | `$app_id` |
| variable | `AZURE_TENANT_ID` | `az account show --query tenantId -o tsv` |
| variable | `AZURE_SUBSCRIPTION_ID` | `$sub` |
| variable | `RESOURCE_GROUP` | `<test-rg>` or `<prod-rg>` |
| variable | `SHARED_RESOURCE_GROUP` | `<shared-rg>` |
| variable | `COSMOS_ACCOUNT_NAME` | output of step 1 |
| variable | `DOCINTEL_NAME` | output of step 1 |
| secret | `APP_SETTINGS` | the environment's `.env` (see below) |

`APP_SETTINGS` holds the content of that environment's `.env`: Telegram, Odoo, Gemini,
policies and the tax map. Cosmos, Blob, Document Intelligence and `APP_ENV` come from Azure,
so they can be left in or out. The workflow validates it with `scripts/app_settings.py`:
- unknown keys and invalid values fail the run;
- `ODOO_ENV` must match the environment;
- identifying values are masked in the logs.

Check a file locally before pasting it:
```bash
uv run python -m scripts.app_settings --env test < .env.test > /dev/null && echo ok
```

## 4. Deploy an environment
*Actions → Deploy → Run workflow*:
1. Run `environment=test`, `mode=what-if`, and read the list of resources that would change.
2. Run `mode=deploy`, with `set_webhook` checked on the first deploy. The run:
   - deploys the Bicep;
   - builds the package for Linux and Python 3.13 and publishes it;
   - smoke-tests that a request without the secret is refused with 401;
   - registers the Telegram webhook.

The run log only shows resource IDs, never settings.

The webhook can also be checked or registered from a terminal. Without `--apply` it only
reads:
```bash
uv run python -m scripts.telegram_webhook --url https://<app>.azurewebsites.net/api/telegram/webhook
```

## 5. Rolling back
Redeploy an earlier commit: *Run workflow* from that commit's ref. Bicep is idempotent
and the package is replaced as a whole. To stop the app at once:
```bash
az functionapp stop -g <env-rg> -n <app>
```
This is also what the budget runbook does.
