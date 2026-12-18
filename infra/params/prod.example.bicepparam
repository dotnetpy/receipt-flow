// Copy to prod.bicepparam (gitignored) and fill in. Secrets are passed by the deploy
// workflow from GitHub Environment secrets, never written here.
using '../env.bicep'

param env = 'prod'
param sharedResourceGroup = '<shared-resource-group>'
param cosmosAccountName = '<output of shared.bicep>'
param docintelName = '<output of shared.bicep>'
