// Shared resources: one per subscription, used by both environments.
// - Cosmos DB free tier (only one free-tier account per subscription).
// - Document Intelligence F0 (only one F0 per subscription).
// Deploy to the shared resource group: az deployment group create -g <shared-rg> -f shared.bicep

@description('EU region for every resource.')
param location string = 'westeurope'

@description('Generic name prefix (no client identifiers).')
@minLength(3)
@maxLength(16)
param prefix string = 'receiptflow'

@description('Shared database throughput (RU/s). The free tier covers 1000 RU/s.')
@maxValue(1000)
param databaseThroughput int = 1000

var suffix = uniqueString(resourceGroup().id)

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: '${prefix}-cosmos-${suffix}'
  location: location
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    enableFreeTier: true // only honoured at creation time
    capacity: {
      totalThroughputLimit: 1000 // hard cap: the account can never be provisioned above the free tier
    }
    locations: [
      {
        locationName: location
        failoverPriority: 0
        isZoneRedundant: false
      }
    ]
    consistencyPolicy: {
      defaultConsistencyLevel: 'Session'
    }
    backupPolicy: {
      type: 'Periodic'
      periodicModeProperties: {
        backupIntervalInMinutes: 240
        backupRetentionIntervalInHours: 8
        backupStorageRedundancy: 'Local'
      }
    }
    enableAutomaticFailover: false
    enableMultipleWriteLocations: false
    disableLocalAuth: false // the adapters authenticate with the account key from app settings
    minimalTlsVersion: 'Tls12'
  }
}

resource database 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-11-15' = {
  parent: cosmos
  name: 'receipt-flow'
  properties: {
    resource: {
      id: 'receipt-flow'
    }
    options: {
      throughput: databaseThroughput // shared by every container of both environments
    }
  }
}

resource docintel 'Microsoft.CognitiveServices/accounts@2024-10-01' = {
  name: '${prefix}-docintel-${suffix}'
  location: location
  kind: 'FormRecognizer'
  sku: {
    name: 'F0'
  }
  properties: {
    customSubDomainName: '${prefix}-docintel-${suffix}'
    publicNetworkAccess: 'Enabled'
  }
}

output cosmosAccountName string = cosmos.name
output cosmosDatabaseName string = database.name
output docintelName string = docintel.name
