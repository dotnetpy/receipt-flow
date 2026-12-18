// Copy to budget.bicepparam (gitignored) and fill in.
using '../budget.bicep'

param sharedResourceGroup = '<shared-resource-group>'
param budgetAmount = 1
param alertEmails = ['<you@example.invalid>']
param budgetStartDate = '2027-01-01'
param runbookUri = 'https://raw.githubusercontent.com/<owner>/<repo>/main/infra/runbooks/stop-function-apps.ps1'
