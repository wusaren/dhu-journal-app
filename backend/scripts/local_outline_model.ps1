[CmdletBinding()]
param(
    [ValidateSet('Evaluate', 'Serve')][string]$Mode = 'Evaluate',
    [ValidateRange(1024, 65535)][int]$Port = 11557,
    [ValidateRange(0, 99)][int]$GpuLayers = 28,
    [ValidatePattern('^(Vulkan[0-9]+)?$')][string]$Device = '',
    [ValidateSet('acceptance', 'holdout', 'research-gap', 'review-negatives', 'real-catalog', 'real-catalog-holdout', 'real-catalog-independent', 'real-catalog-gap', 'real-catalog-gap-fresh', 'real-catalog-unseen')][string]$Suite = 'acceptance',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*\.json$')][string]$ReportName,
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9-]{1,100}$')][string]$CaseId,
    [string]$PdfPath,
    [string]$FixturePath,
    [switch]$UseRecommendedSections
)

$ErrorActionPreference = 'Stop'
if ($Suite -eq 'real-catalog-unseen' -and (!$PdfPath -or !(Test-Path -LiteralPath $PdfPath -PathType Leaf) -or $CaseId)) {
    throw 'The unseen-paper suite takes one -PdfPath matching its frozen rubric, without -CaseId.'
}
if ($FixturePath -and ($Suite -ne 'real-catalog-unseen' -or !(Test-Path -LiteralPath $FixturePath -PathType Leaf))) {
    throw '-FixturePath must name an existing rubric and is only supported by the unseen-paper suite.'
}
if ($UseRecommendedSections -and ($Suite -ne 'real-catalog-unseen' -or $Mode -ne 'Evaluate')) {
    throw '-UseRecommendedSections requires the unseen-paper evaluation suite.'
}
$backend = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$files = Join-Path $backend 'instance/models/outline-local'
$runtime = Join-Path $files 'llama-b6800-win-vulkan'
$weight = Join-Path $files 'Qwen3-4B-Instruct-2507-Q4_K_M.gguf'
$servers = @(Get-ChildItem -LiteralPath $runtime -Filter 'llama-server.exe' -File -Recurse)
if ($servers.Count -ne 1 -or !(Test-Path -LiteralPath $weight -PathType Leaf)) {
    throw 'Expected one verified portable llama-server.exe and the pinned GGUF model under instance/models/outline-local.'
}
$expected = '3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597'
if ((Get-FileHash -LiteralPath $weight -Algorithm SHA256).Hash -ne $expected) {
    throw 'The model SHA-256 does not match the pinned release artifact.'
}

$model = 'qwen3-4b-outline'
$serverArgs = @('-m', $weight, '--host', '127.0.0.1', '--port', "$Port", '--alias', $model,
    '-ngl', "$GpuLayers", '-t', '6', '-c', '4096', '-b', '128', '-ub', '128', '-np', '1', '--no-webui')
if ($Device) { $serverArgs += @('--device', $Device) }
$loopback = "http://127.0.0.1:$Port"
$bindCheck = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
try { $bindCheck.Start() }
catch { throw "The selected loopback port is already in use or cannot be opened: $Port" }
finally { $bindCheck.Stop() }

if ($Mode -eq 'Serve') {
    Write-Output "Local outline model: $loopback/v1 ($model). Use Ctrl+C to stop."
    & $servers[0].FullName @serverArgs
    exit $LASTEXITCODE
}

$python = Join-Path $backend '../.venv-backend/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'The project backend Python environment is missing.' }
$scratch = Join-Path $backend 'temp'
New-Item -ItemType Directory -Path $scratch -Force | Out-Null
$run = 'outline-local-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff')
$outName = if ($ReportName) { $ReportName } else { "$run.json" }
$report = Join-Path $scratch $outName
if (Test-Path -LiteralPath $report) { throw "The report already exists: $report" }

Add-Type -AssemblyName System.Net.Http
$handler = [System.Net.Http.HttpClientHandler]::new()
$handler.UseProxy = $false
$handler.AllowAutoRedirect = $false
$http = [System.Net.Http.HttpClient]::new($handler)
$http.Timeout = [TimeSpan]::FromSeconds(2)
$before = @($env:LOCAL_OUTLINE_MODEL_URL, $env:LOCAL_OUTLINE_MODEL, $env:PYTHONDONTWRITEBYTECODE)
$process = $null
$status = 2
try {
    $processArgs = @($serverArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } })
    $process = Start-Process -FilePath $servers[0].FullName -ArgumentList $processArgs -WindowStyle Hidden -PassThru `
        -WorkingDirectory $servers[0].DirectoryName -RedirectStandardOutput (Join-Path $scratch "$run.out.log") `
        -RedirectStandardError (Join-Path $scratch "$run.err.log")
    $deadline = (Get-Date).AddSeconds(105)
    $ready = $false
    while ((Get-Date) -lt $deadline -and !$process.HasExited) {
        try {
            $response = $http.GetAsync("$loopback/health").GetAwaiter().GetResult()
            try { $ready = $response.IsSuccessStatusCode } finally { $response.Dispose() }
            if ($ready) { break }
        } catch { }
        Start-Sleep -Milliseconds 700
    }
    if (!$ready -or $process.HasExited) { throw "Local model did not start. Read backend/temp/$run.err.log." }
    $env:LOCAL_OUTLINE_MODEL_URL = "$loopback/v1"
    $env:LOCAL_OUTLINE_MODEL = $model
    $env:PYTHONDONTWRITEBYTECODE = '1'
    if ($Suite -eq 'real-catalog-unseen') {
        $caseArgs = @()
        if ($FixturePath) { $caseArgs += @('--fixture', $FixturePath) }
        if ($UseRecommendedSections) { $caseArgs += '--from-recommendations' }
        & $python (Join-Path $PSScriptRoot 'evaluate_unseen_catalog_paper.py') --pdf $PdfPath --generate-local --output $report @caseArgs
    } elseif ($Suite.StartsWith('real-catalog')) {
        $caseArgs = @()
        if ($CaseId) { $caseArgs += @('--only', $CaseId) }
        if ($Suite -eq 'real-catalog-holdout') { $caseArgs += @('--cases', (Join-Path $PSScriptRoot 'data/real_catalog_writing_holdout.json')) }
        if ($Suite -eq 'real-catalog-independent') {
            $caseArgs += @('--cases', (Join-Path $PSScriptRoot 'data/real_catalog_writing_independent.json'),
                '--span-rubric', (Join-Path $PSScriptRoot 'data/real_catalog_outline_span_rubric.json'))
        }
        if ($Suite -eq 'real-catalog-gap') {
            $caseArgs += @('--cases', (Join-Path $PSScriptRoot 'data/real_catalog_writing_gap.json'),
                '--span-rubric', (Join-Path $PSScriptRoot 'data/real_catalog_writing_gap_spans.json'))
        }
        if ($Suite -eq 'real-catalog-gap-fresh') {
            $caseArgs += @('--cases', (Join-Path $PSScriptRoot 'data/real_catalog_writing_gap_fresh.json'),
                '--span-rubric', (Join-Path $PSScriptRoot 'data/real_catalog_writing_gap_fresh_spans.json'))
        }
        & $python (Join-Path $PSScriptRoot 'evaluate_real_catalog_outline.py') --generate-local --output $report @caseArgs
    } else {
        & $python (Join-Path $PSScriptRoot 'evaluate_local_outline_quality.py') --mode local --suite $Suite --output $report
    }
    $status = $LASTEXITCODE
} finally {
    if ($process) {
        if (!$process.HasExited) { Stop-Process -InputObject $process }
        $process.Dispose()
    }
    $http.Dispose()
    $env:LOCAL_OUTLINE_MODEL_URL, $env:LOCAL_OUTLINE_MODEL, $env:PYTHONDONTWRITEBYTECODE = $before
}
exit $status
