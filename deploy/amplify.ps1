[CmdletBinding()]
param(
    [string]$Region = "ap-southeast-2",
    [string]$StackName = "clear-air-window",
    [string]$Profile = "caw-management-deploy",
    [string]$AppName = "clear-air-window",
    [string]$BranchName = "main"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:AWS_PROFILE = $Profile
$toolDirectory = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "Programs\Amazon\AWSCLIV2" } else { $null }
if ($toolDirectory -and (Test-Path -LiteralPath $toolDirectory) -and (($env:Path -split [IO.Path]::PathSeparator) -notcontains $toolDirectory)) {
    $env:Path = "$toolDirectory$([IO.Path]::PathSeparator)$env:Path"
}

function Invoke-Aws([string[]]$Arguments) {
    $output = & aws @Arguments
    if ($LASTEXITCODE -ne 0) { throw "aws $($Arguments[0..1] -join ' ') failed with exit code $LASTEXITCODE" }
    return $output
}

$apiBase = (Invoke-Aws @("cloudformation", "describe-stacks", "--stack-name", $StackName, "--region", $Region,
    "--query", "Stacks[0].Outputs[?OutputKey=='FunctionUrl'].OutputValue", "--output", "text", "--no-cli-pager")).Trim()
if (-not $apiBase -or $apiBase -eq "None") { throw "Could not find the deployed Function URL in stack $StackName" }

$apps = (Invoke-Aws @("amplify", "list-apps", "--region", $Region, "--output", "json", "--no-cli-pager") | ConvertFrom-Json).apps
$app = $apps | Where-Object { $_.name -eq $AppName } | Select-Object -First 1
if (-not $app) {
    $app = (Invoke-Aws @("amplify", "create-app", "--name", $AppName, "--description", "Clear Air Window static dashboard",
        "--platform", "WEB", "--no-enable-branch-auto-build", "--region", $Region, "--output", "json", "--no-cli-pager") | ConvertFrom-Json).app
}
$appId = $app.appId
$branchList = (Invoke-Aws @("amplify", "list-branches", "--app-id", $appId, "--region", $Region, "--output", "json", "--no-cli-pager") | ConvertFrom-Json).branches
if (-not ($branchList | Where-Object { $_.branchName -eq $BranchName })) {
    Invoke-Aws @("amplify", "create-branch", "--app-id", $appId, "--branch-name", $BranchName, "--stage", "PRODUCTION",
        "--no-enable-auto-build", "--description", "Manually deployed static dashboard", "--region", $Region, "--output", "json", "--no-cli-pager") | Out-Null
}

$tempRoot = Join-Path ([IO.Path]::GetTempPath()) ("caw-amplify-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tempRoot | Out-Null
try {
    $assets = Join-Path $tempRoot "web"
    New-Item -ItemType Directory -Path $assets | Out-Null
    Copy-Item -Path (Join-Path (Join-Path (Get-Location) "web") "*") -Destination $assets -Recurse -Force
    [IO.File]::WriteAllText((Join-Path $assets "config.js"), "window.CAW_API_BASE = `"$apiBase`";`n", [Text.UTF8Encoding]::new($false))
    $zipPath = Join-Path $tempRoot "site.zip"
    Compress-Archive -Path (Join-Path $assets "*") -DestinationPath $zipPath -Force

    $deployment = Invoke-Aws @("amplify", "create-deployment", "--app-id", $appId, "--branch-name", $BranchName,
        "--region", $Region, "--output", "json", "--no-cli-pager") | ConvertFrom-Json
    Invoke-WebRequest -Uri $deployment.zipUploadUrl -Method Put -InFile $zipPath -ContentType "application/zip" -UseBasicParsing | Out-Null
    Invoke-Aws @("amplify", "start-deployment", "--app-id", $appId, "--branch-name", $BranchName, "--job-id", $deployment.jobId,
        "--region", $Region, "--output", "json", "--no-cli-pager") | Out-Null

    $deadline = [DateTime]::UtcNow.AddMinutes(5)
    do {
        Start-Sleep -Seconds 5
        $status = (Invoke-Aws @("amplify", "get-job", "--app-id", $appId, "--branch-name", $BranchName, "--job-id", $deployment.jobId,
            "--region", $Region, "--query", "job.summary.status", "--output", "text", "--no-cli-pager")).Trim()
        if ($status -in @("FAILED", "CANCELLED", "CANCELLING")) { throw "Amplify deployment failed with status $status" }
    } while ($status -ne "SUCCEED" -and [DateTime]::UtcNow -lt $deadline)
    if ($status -ne "SUCCEED") { throw "Amplify deployment timed out; last status was $status" }

    $appInfo = Invoke-Aws @("amplify", "get-app", "--app-id", $appId, "--region", $Region, "--output", "json", "--no-cli-pager") | ConvertFrom-Json
    $url = "https://$BranchName.$($appInfo.app.defaultDomain)"
    Write-Host "Amplify UI: $url"
    Write-Host "Amplify app id: $appId"
    & python "deploy/smoke_check.py" $apiBase $url
    if ($LASTEXITCODE -ne 0) { throw "Amplify-hosted dashboard smoke check failed" }
} finally {
    Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
