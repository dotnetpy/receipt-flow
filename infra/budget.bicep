// Subscription cost guardrails (brief §11):
// - monthly budget with alerts at 50/80/100% actual and 100% forecasted;
// - a scheduled Automation runbook that stops tagged Function Apps once the budget is spent;
// - a cost anomaly alert.
// Deploy at subscription scope:
//   az deployment sub create -l italynorth -f budget.bicep -p params/budget.bicepparam
targetScope = 'subscription'

@description('Automation account region: Free Trial/Student subscriptions only allow a few (northeurope in Europe).')
param automationLocation string = 'northeurope'

@description('Resource group for the action group and the Automation account (the shared one).')
param sharedResourceGroup string

@description('Monthly budget in the billing currency.')
param budgetAmount int = 1

@description('Alert recipients (kept in the gitignored parameter file).')
param alertEmails array

@description('First day of the current month, yyyy-MM-01 (budgets cannot start in the past).')
param budgetStartDate string

@description('Raw URL of infra/runbooks/stop-function-apps.ps1 in the public repository.')
param runbookUri string

param prefix string = 'receiptflow'

module guard 'modules/budget-guard.bicep' = {
  name: 'budget-guard'
  scope: resourceGroup(sharedResourceGroup)
  params: {
    location: automationLocation
    prefix: prefix
    alertEmails: alertEmails
    runbookUri: runbookUri
    budgetName: '${prefix}-monthly'
  }
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: '${prefix}-monthly'
  properties: {
    category: 'Cost'
    amount: budgetAmount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: budgetStartDate
    }
    notifications: {
      actual50: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 50
        thresholdType: 'Actual'
        contactEmails: alertEmails
        contactGroups: [guard.outputs.actionGroupId]
      }
      actual80: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: alertEmails
        contactGroups: [guard.outputs.actionGroupId]
      }
      actual100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: alertEmails
        contactGroups: [guard.outputs.actionGroupId]
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: alertEmails
        contactGroups: [guard.outputs.actionGroupId]
      }
    }
  }
}

// The runbook reads the budget and stops sites: Cost Management Reader + Website Contributor.
var roles = {
  costReader: '72fafb9e-0641-4937-9268-a91bfd8191a3'
  websiteContributor: 'de139f84-1756-47ae-9be6-808fbbe84772'
}

resource runbookRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for role in items(roles): {
    name: guid(subscription().id, sharedResourceGroup, prefix, 'automation', role.value)
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', role.value)
      principalId: guard.outputs.automationPrincipalId
      principalType: 'ServicePrincipal'
    }
  }
]

// Daily anomaly alert on the subscription's cost (free Cost Management feature).
resource anomalyAlert 'Microsoft.CostManagement/scheduledActions@2023-11-01' = {
  name: '${prefix}-cost-anomaly'
  kind: 'InsightAlert'
  properties: {
    displayName: 'ReceiptFlow cost anomaly'
    status: 'Enabled'
    viewId: '${subscription().id}/providers/Microsoft.CostManagement/views/ms:DailyAnomalyByResourceGroup'
    notification: {
      to: alertEmails
      subject: 'Cost anomaly detected'
    }
    schedule: {
      frequency: 'Daily'
      startDate: '${budgetStartDate}T00:00:00Z'
      endDate: '${dateTimeAdd('${budgetStartDate}T00:00:00Z', 'P5Y', 'yyyy-MM-dd')}T00:00:00Z' // at most 5 years
    }
  }
}
