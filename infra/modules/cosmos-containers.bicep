// Containers of one environment inside the shared free-tier database (ADR-0004).
// Deployed into the shared resource group from env.bicep.

param cosmosAccountName string
param databaseName string

@allowed(['test', 'prod'])
param env string

var containers = [
  { name: '${env}-messages', partitionKey: '/chat_id' }
  { name: '${env}-errors', partitionKey: '/chat_id' }
  { name: '${env}-posted', partitionKey: '/chat_id' }
  { name: '${env}-runs', partitionKey: '/month' }
]

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' existing = {
  name: cosmosAccountName
}

resource database 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-11-15' existing = {
  parent: cosmos
  name: databaseName
}

// No `options.throughput`: containers share the database throughput (no extra RU/s).
resource container 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = [
  for c in containers: {
    parent: database
    name: c.name
    properties: {
      resource: {
        id: c.name
        partitionKey: {
          paths: [c.partitionKey]
          kind: 'Hash'
        }
      }
    }
  }
]
