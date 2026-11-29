param(
    [ValidatePattern('^[0-9]+$')][string]$CallerIgId = '17841434738617748',
    [string[]]$Accounts,
    [ValidateRange(1, 50)][int]$MaxPostsPerAccount = 12,
    [ValidatePattern('^[A-Za-z0-9_-]+$')][string]$PostId
)

$ErrorActionPreference = 'Stop'
$previousToken = $env:UTSC_META_ACCESS_TOKEN
$previousCaller = $env:UTSC_META_CALLER_IG_ID
$secret = $null
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if ([string]::IsNullOrWhiteSpace($previousToken)) {
        $secret = Read-Host 'Paste your Meta User Access Token (hidden)' -AsSecureString
        if ($secret.Length -eq 0) { throw 'A Meta User Access Token is required.' }
        $env:UTSC_META_ACCESS_TOKEN = [System.Net.NetworkCredential]::new('', $secret).Password
    }
    $env:UTSC_META_CALLER_IG_ID = $CallerIgId
    $collectorArguments = @('-m', 'src.opportunities', 'run', '--max-posts-per-account', $MaxPostsPerAccount)
    if ($Accounts) { $collectorArguments += @('--accounts') + $Accounts }
    if ($PostId) { $collectorArguments += @('--post-id', $PostId) }
    & .\.venv\Scripts\python.exe @collectorArguments
    $collectionExit = $LASTEXITCODE
} finally {
    $env:UTSC_META_ACCESS_TOKEN = $previousToken
    $env:UTSC_META_CALLER_IG_ID = $previousCaller
    if ($null -ne $secret) { $secret.Dispose() }
    Pop-Location
}
exit $collectionExit
