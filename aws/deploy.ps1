# Puts the ticket drop on your AWS account. Safe to run again after a change.
#   powershell -ExecutionPolicy Bypass -File aws\deploy.ps1
# Creates: one stack, one bucket for the code, two secret keys. Nothing is billed by the hour.
# Remove all of it with aws\teardown.ps1.
param(
    [string]$Region = "ap-south-1",
    [string]$Site = "https://ihatemyjavapracs.github.io",
    [int]$Seats = 500,
    [switch]$Yes
)
$env:AWS_PAGER = ""
$env:AWS_DEFAULT_REGION = $Region
$stack = "ticket-drop"
$root = Split-Path $PSScriptRoot -Parent

function Stop-If-Failed($what) {
    if ($LASTEXITCODE -ne 0) { Write-Host "`nStopped: $what failed. The reason is above." -ForegroundColor Red; exit 1 }
}

function New-Secret {
    $bytes = New-Object byte[] 24
    $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $random.GetBytes($bytes)
    return -join ($bytes | ForEach-Object { $_.ToString("x2") })
}

$account = aws sts get-caller-identity --query Account --output text
Stop-If-Failed "checking your sign-in (run: aws login)"
$codeBucket = "ticket-drop-code-$account-$Region"

Write-Host "This will deploy '$stack' to $Region, in the account ending in $($account.Substring(8))."
if (-not $Yes -and (Read-Host "Type yes to continue") -ne "yes") { exit 0 }

Write-Host "`n1/4 Secret keys"
foreach ($name in "/ticket-drop/seed", "/ticket-drop/staff-key") {
    $found = aws ssm describe-parameters --parameter-filters "Key=Name,Values=$name" --query "Parameters[].Name" --output text
    Stop-If-Failed "looking for $name"
    if ($found -ne $name) {
        aws ssm put-parameter --name $name --type SecureString --value (New-Secret) --output text | Out-Null
        Stop-If-Failed "creating $name"
        Write-Host "    created $name"
    } else { Write-Host "    kept $name" }
}

Write-Host "2/4 Uploading the code"
$buckets = (aws s3api list-buckets --query "Buckets[].Name" --output text) -split "\s+"
Stop-If-Failed "listing buckets"
if ($buckets -notcontains $codeBucket) {
    aws s3 mb "s3://$codeBucket" | Out-Null
    Stop-If-Failed "creating the code bucket"
}
$packaged = Join-Path ([System.IO.Path]::GetTempPath()) "ticket-drop-packaged.yaml"
aws cloudformation package --template-file (Join-Path $root "template.yaml") --s3-bucket $codeBucket --output-template-file $packaged | Out-Null
Stop-If-Failed "uploading the code"

Write-Host "3/4 Building everything on AWS (a few minutes)"
# A first deploy that failed leaves an empty shell that has to go before we can try again.
$state = aws cloudformation list-stacks --query "StackSummaries[?StackName=='$stack' && StackStatus!='DELETE_COMPLETE'].StackStatus" --output text
if ($state -eq "ROLLBACK_COMPLETE") {
    aws cloudformation delete-stack --stack-name $stack
    aws cloudformation wait stack-delete-complete --stack-name $stack
}
aws cloudformation deploy --template-file $packaged --stack-name $stack --no-fail-on-empty-changeset `
    --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND --tags project=ticket-drop `
    --parameter-overrides "SiteOrigin=$Site" "Seats=$Seats"
if ($LASTEXITCODE -ne 0) {
    aws cloudformation describe-stack-events --stack-name $stack --output table `
        --query "StackEvents[?contains(ResourceStatus, 'FAILED')].[LogicalResourceId, ResourceStatusReason]"
    Stop-If-Failed "the deploy"
}

Write-Host "4/4 Pointing the website at it"
$api = aws cloudformation describe-stacks --stack-name $stack --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text
$status = aws cloudformation describe-stacks --stack-name $stack --query "Stacks[0].Outputs[?OutputKey=='StatusUrl'].OutputValue" --output text
Stop-If-Failed "reading the addresses"
if ("$api" -notlike "https://*" -or "$status" -notlike "https://*") { Write-Host "Stopped: AWS gave no address for the new API." -ForegroundColor Red; exit 1 }
$config = @"
// Written by aws/deploy.ps1. The website shows the demo unless its address ends in ?live
export const API_URL = '$api';
export const STATUS_URL = '$status';
export const ALWAYS_LIVE = false;
"@
[System.IO.File]::WriteAllText((Join-Path $root "site/config.js"), $config + "`n")

Write-Host "`nDone." -ForegroundColor Green
Write-Host "API:       $api"
Write-Host "Website:   push site/config.js, then open $Site/ticket-drop/?live"
Write-Host "Staff key: aws ssm get-parameter --region $Region --name /ticket-drop/staff-key --with-decryption --query Parameter.Value --output text"
Write-Host "Sell:      powershell -ExecutionPolicy Bypass -File aws\sale.ps1"
Write-Host "Remove:    powershell -ExecutionPolicy Bypass -File aws\teardown.ps1"
