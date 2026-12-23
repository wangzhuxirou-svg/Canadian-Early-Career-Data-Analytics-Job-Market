param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'
$repository = 'wangzhuxirou-svg/Canadian-Early-Career-Data-Analytics-Job-Market'
$api = "https://api.github.com/repos/$repository/actions"
$workflow = 'collect-instagram.yml'
$toronto = [TimeZoneInfo]::FindSystemTimeZoneById('Eastern Standard Time')
$now = [TimeZoneInfo]::ConvertTime([DateTimeOffset]::UtcNow, $toronto)
# Runs created before 20:00 can only serve the previous day's slot.
$start = [TimeZoneInfo]::ConvertTimeToUtc($now.Date.AddHours(20), $toronto).ToString('yyyy-MM-ddTHH:mm:ssZ')
$created = [Uri]::EscapeDataString(">=$start")
$runs = (Invoke-RestMethod "$api/workflows/$workflow/runs?branch=main&created=$created&per_page=100").workflow_runs

foreach ($run in $runs) {
    $jobs = (Invoke-RestMethod "$api/runs/$($run.id)/jobs?per_page=100").jobs
    $complete = $jobs.steps | Where-Object {
        $_.name -eq 'Full Instagram collection completed' -and $_.conclusion -eq 'success'
    }
    if ($complete) {
        [pscustomobject]@{ status = 'complete'; run = $run.html_url }
        return
    }
}

$active = $runs | Where-Object { $_.status -ne 'completed' } | Select-Object -First 1
if ($active) {
    [pscustomobject]@{ status = 'in_progress'; run = $active.html_url }
    return
}

if ($now.Hour -lt 22 -or $CheckOnly) {
    [pscustomobject]@{ status = 'missing'; date = $now.ToString('yyyy-MM-dd'); dispatched = $false }
    return
}

$previousRecovery = $runs | Where-Object {
    $_.event -eq 'workflow_dispatch' -and $_.display_title -eq 'Automatic Instagram collection recovery'
} | Select-Object -First 1
if ($previousRecovery) {
    throw "Automatic recovery already ran without completing today's collection: $($previousRecovery.html_url)"
}

$env:GIT_TERMINAL_PROMPT = '0'
$credential = "protocol=https`nhost=github.com`npath=$repository.git`n`n" | git credential fill
$token = ($credential | Where-Object { $_ -like 'password=*' }) -replace '^password=', ''
if (!$token) { throw 'GitHub credential unavailable for full collection dispatch.' }
$headers = @{ Authorization = "Bearer $token"; Accept = 'application/vnd.github+json' }
$body = @{
    ref = 'main'
    inputs = @{ full_collect = $true; recover_automatically = $true }
    return_run_details = $true
} | ConvertTo-Json -Compress
$dispatch = Invoke-RestMethod "$api/workflows/$workflow/dispatches" -Headers $headers -Method Post -ContentType 'application/json' -Body $body
[pscustomobject]@{ status = 'dispatched'; run = $dispatch.html_url; id = $dispatch.workflow_run_id }
