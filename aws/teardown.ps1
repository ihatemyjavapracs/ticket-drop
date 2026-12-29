# Removes everything deploy.ps1 made, then looks for anything left behind.
#   powershell -ExecutionPolicy Bypass -File aws\teardown.ps1
# Safe to run twice. It touches only things named ticket-drop.
param([string]$Region = "ap-south-1", [switch]$Yes)
$env:AWS_PAGER = ""
$env:AWS_DEFAULT_REGION = $Region
$stack = "ticket-drop"

$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0) { Write-Host "Sign in first: aws login" -ForegroundColor Red; exit 1 }
Write-Host "This deletes the ticket drop in $Region, with every seat, order and ticket. It cannot be undone."
if (-not $Yes -and (Read-Host "Type delete to continue") -ne "delete") { exit 0 }

function Get-Stack {
    aws cloudformation list-stacks --query "StackSummaries[?StackName=='$stack' && StackStatus!='DELETE_COMPLETE'].StackStatus" --output text
}
function Get-Mine($text) { @($text -split "\s+" | Where-Object { $_ -and $_ -ne "None" }) }

if (Get-Stack) {
    # Ask for the parts themselves, so this also works after a deploy that failed halfway.
    $part = "StackResources[?LogicalResourceId=='{0}'].PhysicalResourceId"
    $clock = aws cloudformation describe-stack-resources --stack-name $stack --query ($part -f "Clock") --output text
    $bucket = aws cloudformation describe-stack-resources --stack-name $stack --query ($part -f "StatusBucket") --output text
    if ($clock -and $clock -ne "None") {
        Write-Host "1/4 Stopping any running sale"
        foreach ($run in Get-Mine (aws stepfunctions list-executions --state-machine-arn $clock --status-filter RUNNING --query "executions[].executionArn" --output text)) {
            aws stepfunctions stop-execution --execution-arn $run --output text | Out-Null
        }
    }
    if ($bucket -and $bucket -ne "None") {
        Write-Host "2/4 Emptying the status bucket (AWS will not delete a full one)"
        aws s3 rm "s3://$bucket" --recursive | Out-Null
    }
    Write-Host "3/4 Deleting the stack (a few minutes)"
    aws cloudformation delete-stack --stack-name $stack
    aws cloudformation wait stack-delete-complete --stack-name $stack
}

Write-Host "4/4 Deleting the code bucket, secret keys and old logs"
$codeBucket = "ticket-drop-code-$account-$Region"
if ((Get-Mine (aws s3api list-buckets --query "Buckets[].Name" --output text)) -contains $codeBucket) {
    aws s3 rb "s3://$codeBucket" --force | Out-Null
}
foreach ($name in Get-Mine (aws ssm describe-parameters --parameter-filters "Key=Name,Option=BeginsWith,Values=/ticket-drop/" --query "Parameters[].Name" --output text)) {
    aws ssm delete-parameter --name $name
}
$logQuery = "logGroups[].logGroupName"
foreach ($name in Get-Mine (aws logs describe-log-groups --log-group-name-prefix "/aws/lambda/$stack-" --query $logQuery --output text)) {
    aws logs delete-log-group --log-group-name $name
}

Write-Host "`nLooking for anything left in $Region"
$failed = $false
$left = 0
$checks = [ordered]@{
    "stack"          = { Get-Stack }
    "clock"          = { aws stepfunctions list-state-machines --query "stateMachines[?name=='$stack-clock'].name" --output text }
    "buckets"        = { aws s3api list-buckets --bucket-region $Region --query "Buckets[?starts_with(Name, '$stack-')].Name" --output text }
    "database"       = { aws dynamodb list-tables --query "TableNames[?starts_with(@, '$stack-')]" --output text }
    "functions"      = { aws lambda list-functions --query "Functions[?starts_with(FunctionName, '$stack-')].FunctionName" --output text }
    "queues"         = { aws sqs list-queues --queue-name-prefix "$stack-" --query "QueueUrls" --output text }
    "secret keys"    = { aws ssm describe-parameters --parameter-filters "Key=Name,Option=BeginsWith,Values=/ticket-drop/" --query "Parameters[].Name" --output text }
    "logs"           = { aws logs describe-log-groups --log-group-name-prefix "/aws/lambda/$stack-" --query $logQuery --output text }
}
foreach ($what in $checks.Keys) {
    $found = Get-Mine (& $checks[$what])
    if ($LASTEXITCODE -ne 0) { $failed = $true; Write-Host "  could not check: $what" -ForegroundColor Red }
    elseif ($found.Count) { $left += $found.Count; Write-Host "  LEFT  ${what}: $found" -ForegroundColor Red }
    else { Write-Host "  gone  $what" }
}
if ($failed -or $left) { Write-Host "`nNot finished. Run this again, or send the lines above to get help." -ForegroundColor Red; exit 1 }
Write-Host "`nEverything is gone from $Region." -ForegroundColor Green
