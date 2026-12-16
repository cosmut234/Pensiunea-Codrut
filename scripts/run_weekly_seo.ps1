# Windows PowerShell 5.1 / PowerShell 7. Default: prepare a local review only.
[CmdletBinding(DefaultParameterSetName = 'Review')]
param(
    [Parameter(ParameterSetName = 'Collect')][switch]$CollectOnly,
    [Parameter(ParameterSetName = 'Publish')][switch]$Publish
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tools = Join-Path $env:LOCALAPPDATA 'CodrutWeeklySEO'
$python = Join-Path $tools 'venv\Scripts\python.exe'
$lock = New-Object System.Threading.Mutex($false, 'Local\CodrutWeeklySEO')
$locked = $false
$previousNodePath = $env:NODE_PATH

function Invoke-WeeklyCommand {
    $Program = $args[0]
    $Arguments = $args[1..($args.Count - 1)]
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed ($LASTEXITCODE)" }
}

function Copy-WeeklyTrendsCache {
    param([string]$From, [string]$To)
    foreach ($file in 'trends_cache.json','trending_now_ro.json') {
        $source = Join-Path $From "data\$file"
        if (Test-Path -LiteralPath $source -PathType Leaf) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $To "data\$file")
        }
    }
}

Push-Location $root
try {
    $locked = $lock.WaitOne(0)
    if (-not $locked) { throw 'Another weekly SEO run is active.' }
    if (-not (Test-Path $python)) { Invoke-WeeklyCommand python -m venv "$tools\venv" }
    if (-not $CollectOnly) {
        # Isolate npm ci, generated CSS, staging and commits from the owner's working directory.
        $run = Join-Path $tools ('review-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        if ($Publish) {
            Invoke-WeeklyCommand gh auth status
            $origin = (Invoke-WeeklyCommand git remote get-url origin)
            Invoke-WeeklyCommand git clone --single-branch --branch master --depth 1 $origin $run
        } else {
            Invoke-WeeklyCommand git clone --no-hardlinks --single-branch $root $run
        }
        Write-Host "Review directory: $run"
        Set-Location -LiteralPath $run
        # A fresh clone lacks the ignored facts and the editorial output directory.
        Invoke-WeeklyCommand git check-ignore -q data/pensiune_facts.json
        New-Item -ItemType Directory -Path .\data, .\reports -Force | Out-Null
        Copy-Item -LiteralPath "$root\data\pensiune_facts.json" -Destination .\data
        Get-ChildItem -Path "$root\data\trends_manual*.csv" -File | Copy-Item -Destination .\data
        Copy-WeeklyTrendsCache -From $root -To $run
    }
    Invoke-WeeklyCommand $python -m pip install -q -r requirements.txt
    Invoke-WeeklyCommand $python -m unittest discover -s scripts -p 'test_weekly*.py'
    Invoke-WeeklyCommand $python scripts/collect_data.py
    if ($CollectOnly) { return }
    Copy-WeeklyTrendsCache -From $run -To $root
    $day = (Get-Content data/weekly_snapshot.json -Raw -Encoding UTF8 | ConvertFrom-Json).date
    $branch = "auto/seo-$day"
    if ($Publish -and (Invoke-WeeklyCommand git ls-remote origin "refs/heads/$branch")) {
        Write-Host "Existing branch preserved: $branch"
        return
    }

    $prompt = '$pensiune-trends-seo Follow .agents/skills/pensiune-trends-seo/SKILL.md using the existing snapshot. Write in Romanian. Do not commit.'
    $private = @{}
    try {
        foreach ($name in 'GOOGLE_SERVICE_ACCOUNT_JSON','GA4_SERVICE_ACCOUNT_JSON','GSC_SERVICE_ACCOUNT_JSON','GA4_PROPERTY_ID','GSC_SITE_URL','SERPAPI_KEY','GH_TOKEN','GITHUB_TOKEN') {
            $private[$name] = [Environment]::GetEnvironmentVariable($name)
            [Environment]::SetEnvironmentVariable($name, $null)
        }
        Invoke-WeeklyCommand codex exec --sandbox workspace-write $prompt
    } finally {
        foreach ($key in $private.Keys) { [Environment]::SetEnvironmentVariable($key, $private[$key]) }
    }

    Invoke-WeeklyCommand $python scripts/check_weekly.py $day
    Invoke-WeeklyCommand npm.cmd ci
    Invoke-WeeklyCommand npm.cmd run build:css
    Invoke-WeeklyCommand npm.cmd test
    Invoke-WeeklyCommand node --test scripts/test-repository.mjs
    Invoke-WeeklyCommand npm.cmd install --prefix $tools --no-save playwright@1.66.0
    $env:NODE_PATH = Join-Path $tools 'node_modules'
    Invoke-WeeklyCommand node scripts/verify-analytics.cjs
    Invoke-WeeklyCommand node scripts/verify-attribution.cjs
    $changes = Invoke-WeeklyCommand git diff --cached --name-only
    if (-not $changes) { Write-Host 'No editorial changes.'; return }
    Write-Host "Review staged files in $run"
    $changes
    if ($Publish) {
        Invoke-WeeklyCommand git switch -c $branch
        Invoke-WeeklyCommand git commit -m "SEO $day"
        Invoke-WeeklyCommand git push origin "HEAD:refs/heads/$branch"
        Invoke-WeeklyCommand gh pr create --base master --head $branch --title "SEO $day" --body "Review reports/weekly-$day.md and verify factual claims."
    }
} finally {
    $env:NODE_PATH = $previousNodePath
    Pop-Location
    if ($locked) { $lock.ReleaseMutex() }
    $lock.Dispose()
}
