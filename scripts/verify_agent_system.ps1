param([switch]$Build)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv-agent-tests\Scripts\python.exe'
$packages = Join-Path $env:USERPROFILE 'Downloads\setup_scripts_windows\setup_scripts_windows\agent-studio\backend\.venv\Lib\site-packages'
if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $packages)) { throw 'The isolated test runtime or Core SDK dependencies are missing.' }
$oldPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = $packages
    $env:PYTHONIOENCODING = 'utf-8'
    Push-Location (Join-Path $root 'backend')
    try {
        & $python -m unittest discover -s tests -p 'test_agent*.py'
        if ($LASTEXITCODE -ne 0) { throw 'Agent regression failed.' }
        & $python -m unittest tests.test_dynamic_agent -q
        if ($LASTEXITCODE -ne 0) { throw 'Dynamic Agent regression failed.' }
        & $python -m unittest tests.test_knowledge_catalog -q
        if ($LASTEXITCODE -ne 0) { throw 'Knowledge catalog regression failed.' }
        & $python -m unittest tests.test_knowledge_terms -q
        if ($LASTEXITCODE -ne 0) { throw 'Corpus resource regression failed.' }
        & $python -m unittest tests.test_knowledge_papers -q
        if ($LASTEXITCODE -ne 0) { throw 'Thesis resource regression failed.' }
        & $python -m unittest tests.test_knowledge_search -q
        if ($LASTEXITCODE -ne 0) { throw 'Local knowledge retrieval regression failed.' }
        & $python -m unittest tests.test_knowledge_evaluation -q
        if ($LASTEXITCODE -ne 0) { throw 'Knowledge acceptance scorer regression failed.' }
    } finally { Pop-Location }
    if ($Build) {
        Push-Location (Join-Path $root 'front\dhu-Journal-app')
        try {
            & npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
        } finally { Pop-Location }
    }
    Write-Output 'PASS: local regressions completed. No production DB migration or paid API acceptance was performed.'
} finally { $env:PYTHONPATH = $oldPath }
