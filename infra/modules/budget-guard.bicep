// Action group (email) and an Automation runbook that stops tagged Function Apps when the
// monthly budget is spent. The runbook runs every 6 hours: about 2 minutes of job time a
// day, well inside the 500 free minutes per month. Cost data lags several hours anyway,
// so this is as fast as a webhook-triggered stop would be, without a deployment script.

param location string
param prefix string
param alertEmails array
param runbookUri string
param budgetName string

@description('Base time for the schedule; defaults to the deployment time.')
param scheduleStart string = dateTimeAdd(utcNow(), 'PT1H')

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: '${prefix}-budget'
  location: 'global'
  properties: {
    groupShortName: 'rf-budget'
    enabled: true
    emailReceivers: [
      for (email, index) in alertEmails: {
        name: 'email-${index}'
        emailAddress: email
        useCommonAlertSchema: true
      }
    ]
  }
}

resource automation 'Microsoft.Automation/automationAccounts@2023-11-01' = {
  name: '${prefix}-automation'
  location: location
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    sku: {
      name: 'Basic'
    }
    publicNetworkAccess: true
  }
}

resource runbook 'Microsoft.Automation/automationAccounts/runbooks@2023-11-01' = {
  parent: automation
  name: 'stop-function-apps'
  location: location
  properties: {
    runbookType: 'PowerShell72'
    logProgress: false
    logVerbose: false
    publishContentLink: {
      uri: runbookUri
    }
  }
}

resource schedule 'Microsoft.Automation/automationAccounts/schedules@2023-11-01' = {
  parent: automation
  name: 'every-6-hours'
  properties: {
    frequency: 'Hour'
    interval: 6
    startTime: scheduleStart
    timeZone: 'UTC'
  }
}

resource jobSchedule 'Microsoft.Automation/automationAccounts/jobSchedules@2023-11-01' = {
  parent: automation
  name: guid(automation.id, runbook.name, schedule.name)
  properties: {
    runbook: {
      name: runbook.name
    }
    schedule: {
      name: schedule.name
    }
    parameters: {
      BudgetName: budgetName
    }
  }
}

output actionGroupId string = actionGroup.id
output automationPrincipalId string = automation.identity.principalId
