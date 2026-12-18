// One environment (test or prod): storage, logs, Flex Consumption Function App and the
// environment's Cosmos containers. Deploy to the environment's resource group:
//   az deployment group create -g <env-rg> -f env.bicep -p params/<env>.bicepparam
// Always run `what-if` first and get approval (brief §11).

@allowed(['test', 'prod'])
param env string

param location string = 'italynorth'

@minLength(3)
@maxLength(12)
param prefix string = 'receiptflow'

@description('Resource group holding the shared Cosmos DB and Document Intelligence.')
param sharedResourceGroup string
param cosmosAccountName string
param cosmosDatabaseName string = 'receipt-flow'
param docintelName string

@description('Days to keep raw Telegram files (they are attached to the Odoo bill by then).')
@minValue(7)
param rawRetentionDays int = 90

@description('Days to keep daily XLSX reports.')
@minValue(7)
param reportsRetentionDays int = 180

@description('Log Analytics daily ingestion cap in GB (5 GB/month are free).')
param logDailyCapGb string = '0.1'

@allowed([512, 2048, 4096])
param instanceMemoryMB int = 512

@description('Lowest value Flex Consumption accepts.')
@minValue(40)
param maximumInstanceCount int = 40

param pythonVersion string = '3.13'

@description('Daily run schedule, NCRONTAB in UTC.')
param dailyRunSchedule string = '0 0 6-19 * * *' // hourly; the app keeps 8-20 Milan (DST-safe)

@description('Settings from GitHub Environment secrets (Telegram, Odoo, Gemini, policies).')
@secure()
param externalSettings object = {}

var suffix = uniqueString(resourceGroup().id)
var storageName = take(toLower('${prefix}${env}${suffix}'), 24)
var deploymentContainer = 'deployment-package'
var tags = {
  app: 'receipt-flow'
  env: env
  'budget-guard': 'true' // the budget runbook stops Function Apps carrying this tag
}

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' existing = {
  name: cosmosAccountName
  scope: resourceGroup(sharedResourceGroup)
}

resource docintel 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = {
  name: docintelName
  scope: resourceGroup(sharedResourceGroup)
}

module containers 'modules/cosmos-containers.bicep' = {
  name: 'cosmos-containers-${env}'
  scope: resourceGroup(sharedResourceGroup)
  params: {
    cosmosAccountName: cosmosAccountName
    databaseName: cosmosDatabaseName
    env: env
  }
}

// ------------------------------------------------------------------ storage

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource filesContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: '${env}-files'
}

resource packageContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: deploymentContainer
}

resource lifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'delete-raw'
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: ['blockBlob']
              prefixMatch: ['${env}-files/raw/']
            }
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: rawRetentionDays
                }
              }
            }
          }
        }
        {
          name: 'delete-reports'
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: ['blockBlob']
              prefixMatch: ['${env}-files/reports/']
            }
            actions: {
              baseBlob: {
                delete: {
                  daysAfterModificationGreaterThan: reportsRetentionDays
                }
              }
            }
          }
        }
      ]
    }
  }
}

// ------------------------------------------------------------------ logs

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-${env}-logs'
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
    workspaceCapping: {
      dailyQuotaGb: json(logDailyCapGb)
    }
  }
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: '${prefix}-${env}-insights'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    SamplingPercentage: 50
    DisableIpMasking: false
  }
}

// ------------------------------------------------------------------ functions

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: '${prefix}-${env}-plan'
  location: location
  tags: tags
  kind: 'functionapp'
  sku: {
    tier: 'FlexConsumption'
    name: 'FC1'
  }
  properties: {
    reserved: true // Linux
  }
}

var storageConnection = 'DefaultEndpointsProtocol=https;AccountName=${storage.name};EndpointSuffix=${environment().suffixes.storage};AccountKey=${storage.listKeys().keys[0].value}'

resource functionApp 'Microsoft.Web/sites@2024-04-01' = {
  name: '${prefix}-${env}-func-${suffix}'
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
    }
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${storage.properties.primaryEndpoints.blob}${deploymentContainer}'
          authentication: {
            type: 'SystemAssignedIdentity'
          }
        }
      }
      scaleAndConcurrency: {
        maximumInstanceCount: maximumInstanceCount
        instanceMemoryMB: instanceMemoryMB
        // no alwaysReady instances: scale to zero, pay nothing when idle
      }
      runtime: {
        name: 'python'
        version: pythonVersion
      }
    }
  }
  dependsOn: [packageContainer]
}

resource appSettings 'Microsoft.Web/sites/config@2024-04-01' = {
  parent: functionApp
  name: 'appsettings'
  properties: union(externalSettings, {
    AzureWebJobsStorage__accountName: storage.name
    APPLICATIONINSIGHTS_CONNECTION_STRING: insights.properties.ConnectionString
    APP_ENV: env
    DAILY_RUN_SCHEDULE: dailyRunSchedule
    // Azure-internal secrets are read here and never pass through GitHub.
    COSMOS_ENDPOINT: cosmos.properties.documentEndpoint
    COSMOS_KEY: cosmos.listKeys().primaryMasterKey
    COSMOS_DATABASE: cosmosDatabaseName
    BLOB_CONNECTION_STRING: storageConnection
    DOCINTEL_ENDPOINT: docintel.properties.endpoint
    DOCINTEL_KEY: docintel.listKeys().key1
  })
}

// Storage Blob Data Owner: host storage and the deployment package via managed identity.
resource blobOwner 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, functionApp.id, 'blob-data-owner')
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
    )
    principalId: functionApp.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

output functionAppName string = functionApp.name
output webhookUrl string = 'https://${functionApp.properties.defaultHostName}/api/telegram/webhook'
output storageAccountName string = storage.name
