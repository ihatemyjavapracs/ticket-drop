# Starts one sale. People can join straight away.
#   powershell -ExecutionPolicy Bypass -File aws\sale.ps1 -Minutes 3
param(
    [string]$Region = "ap-south-1",
    [int]$Minutes = 3,     # until the draw
    [int]$Lasts = 30,      # how long the sale may run if it does not sell out
    [switch]$New           # erase the last sale first, tickets included
)
$env:AWS_PAGER = ""
$env:AWS_DEFAULT_REGION = $Region
$temp = [System.IO.Path]::GetTempPath()

function Stop-If-Failed($what) {
    if ($LASTEXITCODE -ne 0) { Write-Host "`nStopped: $what failed. The reason is above." -ForegroundColor Red; exit 1 }
}

$clock = aws cloudformation describe-stacks --stack-name ticket-drop --query "Stacks[0].Outputs[?OutputKey=='ClockArn'].OutputValue" --output text
Stop-If-Failed "finding the stack (did you deploy?)"
$running = aws stepfunctions list-executions --state-machine-arn $clock --status-filter RUNNING --query "length(executions)" --output text
Stop-If-Failed "looking for a running sale"
if ($running -ne "0") { Write-Host "A sale is already running."; exit 1 }

if ($New) {
    if ((Read-Host "This erases the last sale and its tickets. Type erase to continue") -ne "erase") { exit 0 }
    $gate = aws cloudformation describe-stacks --stack-name ticket-drop --query "Stacks[0].Outputs[?OutputKey=='GateName'].OutputValue" --output text
    $ask = Join-Path $temp "ticket-drop-erase.json"
    $answer = Join-Path $temp "ticket-drop-answer.json"
    [System.IO.File]::WriteAllText($ask, '{"action": "erase"}')
    $problem = aws lambda invoke --function-name $gate --cli-binary-format raw-in-base64-out --payload "file://$ask" --cli-read-timeout 130 --query FunctionError --output text $answer
    Stop-If-Failed "erasing the last sale"
    if ($problem -ne "None") { Get-Content $answer; Write-Host "The last sale was not erased."; exit 1 }
}

$start = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + 60 * $Minutes
$file = Join-Path $temp "ticket-drop-sale.json"
[System.IO.File]::WriteAllText($file, "{`"sale_at`": $start, `"ends_at`": $($start + 60 * $Lasts)}")
$run = aws stepfunctions start-execution --state-machine-arn $clock --input "file://$file" --query executionArn --output text
Stop-If-Failed "starting the clock"
Start-Sleep -Seconds 8
$state = aws stepfunctions describe-execution --execution-arn $run --query status --output text
if ($state -ne "RUNNING") {
    aws stepfunctions describe-execution --execution-arn $run --query "[error, cause]" --output text
    Write-Host "The sale did not start. If the last sale is still stored, run this again with -New."
    exit 1
}
Write-Host "Doors are open. The draw is at $([DateTimeOffset]::FromUnixTimeSeconds($start).LocalDateTime.ToString('HH:mm:ss'))." -ForegroundColor Green
