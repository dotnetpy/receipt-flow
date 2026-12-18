<#
.SYNOPSIS
    Stops every Function App tagged budget-guard=true once the monthly budget is spent.

.DESCRIPTION
    Runs in Azure Automation (PowerShell 7.2) with the account's managed identity, which
    holds Cost Management Reader and Website Contributor on the subscription. Idempotent:
    already stopped apps are skipped. Restart manually after reviewing costs.
#>
param(
    [Parameter(Mandatory = $true)]
    [string] $BudgetName
)

$ErrorActionPreference = 'Stop'
Connect-AzAccount -Identity | Out-Null

$budget = Get-AzConsumptionBudget -Name $BudgetName
$spent = [decimal] $budget.CurrentSpend.Amount
$limit = [decimal] $budget.Amount
Write-Output "Budget '$BudgetName': spent $spent of $limit"

if ($spent -lt $limit) {
    Write-Output 'Within budget; nothing to do.'
    return
}

$apps = Get-AzResource -ResourceType 'Microsoft.Web/sites' -TagName 'budget-guard' -TagValue 'true'
foreach ($app in $apps) {
    $site = Get-AzWebApp -ResourceGroupName $app.ResourceGroupName -Name $app.Name
    if ($site.State -eq 'Stopped') {
        Write-Output "Already stopped: $($app.Name)"
        continue
    }
    Stop-AzWebApp -ResourceGroupName $app.ResourceGroupName -Name $app.Name | Out-Null
    Write-Output "Stopped: $($app.Name)"
}
