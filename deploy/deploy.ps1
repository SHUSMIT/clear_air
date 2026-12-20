[CmdletBinding()]
param(
    [string]$Region = "ap-southeast-2",
    [string]$StackName = "clear-air-window",
    [string]$OpenAQKeyParam = "/clear-air-window/openaq-key",
    [string]$ImageRepository = "clearairwindowcfddbe27/recommendfunctiond9bf96c4repo",
    [string]$AllowedOrigin = "*",
    [string]$Profile = "caw-management-deploy",
    [string]$ExpectedAccountId = "373220260432",
    [switch]$EnableIngest = $true
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:AWS_PROFILE = $Profile

# Per-user installs are not always added to PATH in an already-open terminal.
$toolDirectories = @()
if ($env:LOCALAPPDATA) {
    $toolDirectories = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Amazon\AWSCLIV2"),
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin")
    )
}
foreach ($directory in $toolDirectories) {
    if ((Test-Path -LiteralPath $directory) -and (($env:Path -split [IO.Path]::PathSeparator) -notcontains $directory)) {
        $env:Path = "$directory$([IO.Path]::PathSeparator)$env:Path"
    }
}

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program failed with exit code $LASTEXITCODE"
    }
}

Write-Host "== verify AWS identity for profile $Profile before creating or changing resources"
$identityJson = & aws sts get-caller-identity --region $Region --output json --no-cli-pager
if ($LASTEXITCODE -ne 0) { throw "AWS sign-in failed for profile '$Profile'. Configure SSO and run 'aws sso login --profile $Profile'." }
$identity = $identityJson | ConvertFrom-Json
if ($identity.Account -ne $ExpectedAccountId) {
    throw "Refusing to deploy to account $($identity.Account); expected $ExpectedAccountId."
}
Write-Host "verified account $($identity.Account), caller $($identity.Arn), region $Region"

if ($EnableIngest) {
    Write-Host "== 1/5 store the OpenAQ key in SSM (SecureString) for scheduled live ingest"
    $key = $null
    $envFile = Join-Path (Get-Location) ".env"
    if (Test-Path -LiteralPath $envFile) {
        $line = Get-Content -LiteralPath $envFile | Where-Object { $_ -match '^\s*OPENAQ_API_KEY\s*=' } | Select-Object -First 1
        if ($line) { $key = ($line -split '=', 2)[1].Trim().Trim('"').Trim("'") }
    }
    if ($key -and $key -ne "PASTE_YOUR_KEY_HERE") {
        $existingKeyJson = & aws ssm get-parameter --region $Region --name $OpenAQKeyParam --with-decryption --output json --no-cli-pager 2>$null
        $existingKey = $null
        if ($LASTEXITCODE -eq 0) { $existingKey = ($existingKeyJson | ConvertFrom-Json).Parameter.Value }
        if ($existingKey -cne $key) {
            Invoke-Checked "aws" @("ssm", "put-parameter", "--region", $Region, "--name", $OpenAQKeyParam, "--type", "SecureString", "--value", $key, "--overwrite", "--no-cli-pager")
            Write-Host "updated $OpenAQKeyParam"
        } else {
            Write-Host "SSM key is current; keeping existing parameter version"
        }
        $existingKeyJson = $null
        $existingKey = $null
    } else {
        throw "EnableIngest requires a real OPENAQ_API_KEY in .env."
    }
    $key = $null
} else {
    Write-Host "== 1/5 replay-only deployment: skipping key storage and scheduled ingest"
}

Write-Host "== 2/5 build and push one container image for both Lambda handlers"
$env:DOCKER_DEFAULT_PLATFORM = "linux/amd64"
$env:BUILDX_NO_DEFAULT_ATTESTATIONS = "1"
$accountId = $identity.Account
$registry = "$accountId.dkr.ecr.$Region.amazonaws.com"
$imageTag = "clear-air-window-" + (Get-Date -Format "yyyyMMddHHmmss")
$imageUri = "$registry/$ImageRepository`:$imageTag"
try {
    & aws ecr describe-repositories --repository-names $ImageRepository --region $Region --no-cli-pager *> $null
    if ($LASTEXITCODE -ne 0) { throw "repository missing" }
} catch {
    Invoke-Checked "aws" @("ecr", "create-repository", "--repository-name", $ImageRepository, "--region", $Region, "--image-scanning-configuration", "scanOnPush=true", "--no-cli-pager")
}
$dockerConfig = Join-Path ([IO.Path]::GetTempPath()) ("caw-docker-ecr-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $dockerConfig | Out-Null
$previousDockerConfig = $env:DOCKER_CONFIG
$env:DOCKER_CONFIG = $dockerConfig
try {
    $password = & aws ecr get-login-password --region $Region --no-cli-pager
    if ($LASTEXITCODE -ne 0) { throw "Could not get ECR login password" }
    $auth = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("AWS:$password"))
    $dockerAuth = @{ auths = @{ $registry = @{ auth = $auth } } } | ConvertTo-Json -Depth 5 -Compress
    [IO.File]::WriteAllText((Join-Path $dockerConfig "config.json"), $dockerAuth, [Text.UTF8Encoding]::new($false))
    $password = $null
    Invoke-Checked "docker" @("--config", $dockerConfig, "build", "--platform", "linux/amd64", "--tag", $imageUri, "--file", "deploy/Dockerfile", ".")
    Invoke-Checked "docker" @("--config", $dockerConfig, "run", "--rm", "--entrypoint", "python", $imageUri, "-c", "import catboost, scipy; print('CatBoost and SciPy runtime OK')")
    Invoke-Checked "docker" @("--config", $dockerConfig, "push", $imageUri)
} finally {
    $env:DOCKER_CONFIG = $previousDockerConfig
    Remove-Item -LiteralPath $dockerConfig -Recurse -Force -ErrorAction SilentlyContinue
}

$ingest = if ($EnableIngest) { "true" } else { "false" }
Write-Host "== 3/5 deploy the stack"
Invoke-Checked "aws" @(
    "cloudformation", "deploy", "--template-file", "deploy/template.yaml", "--stack-name", $StackName, "--region", $Region,
    "--capabilities", "CAPABILITY_IAM", "--no-fail-on-empty-changeset", "--no-cli-pager",
    "--parameter-overrides", "AllowedOrigin=$AllowedOrigin", "OpenAQKeyParam=$OpenAQKeyParam",
    "EnableIngest=$ingest", "ContainerImageUri=$imageUri"
)

function Get-StackOutput([string]$Name) {
    $query = "Stacks[0].Outputs[?OutputKey=='$Name'].OutputValue"
    $value = & aws cloudformation describe-stacks --stack-name $StackName --region $Region --query $query --output text --no-cli-pager
    if ($LASTEXITCODE -ne 0 -or -not $value -or $value -eq "None") { throw "Could not read CloudFormation output $Name" }
    return $value.Trim()
}

$bucket = Get-StackOutput "SnapshotBucketName"
$url = Get-StackOutput "FunctionUrl"
Write-Host "== 4/5 upload the snapshot to s3://$bucket/snapshot"
$includes = @(
    "stations.parquet", "hourly_pm25.parquet", "weather.parquet", "daily.parquet", "grounds.csv",
    "model_*", "model_meta.json", "moments.json", "backtest.json", "snapshot_meta.json", "weather_meta.json",
    "manifest.json", "clean_log.json", "stations_report.json", "grounds_report.md"
)
$syncArgs = @("s3", "sync", "data/snapshot", "s3://$bucket/snapshot", "--exclude", "*")
foreach ($item in $includes) { $syncArgs += @("--include", $item) }
$syncArgs += "--no-cli-pager"
Invoke-Checked "aws" $syncArgs

Write-Host "== 5/5 verify the dashboard and API on the same HTTPS Function URL"
Write-Host "Function URL: $url"
Write-Host "UI URL: $url"
Write-Host "== remote smoke check"
Invoke-Checked "python" @("deploy/smoke_check.py", $url, $url)
Write-Host "== deploy and verify the static dashboard on AWS Amplify"
$nestedPowerShell = if (Get-Command pwsh -ErrorAction SilentlyContinue) { "pwsh" } else { "powershell" }
Invoke-Checked $nestedPowerShell @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "deploy/amplify.ps1", "-Region", $Region, "-StackName", $StackName, "-Profile", $Profile)
