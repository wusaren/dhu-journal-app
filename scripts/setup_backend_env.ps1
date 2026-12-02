param([string]$BasePython = 'C:\Program Files\Python39\python.exe')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$environment = Join-Path $root '.venv-backend'
$python = Join-Path $environment 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $BasePython)) { throw 'The existing backend Python was not found.' }
if (-not (Test-Path -LiteralPath $python)) {
    & $BasePython -m venv --system-site-packages $environment
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the project-local backend environment.' }
}
$oldPath = $env:PYTHONPATH
try {
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    & $python -m pip install --disable-pip-version-check 'python-docx==1.2.0' 'psutil==7.0.0'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the comment/process-control dependencies into the project-local environment.' }
    & $python -c "from docx import Document; import flask,flask_security,flask_session,redis,psutil; assert hasattr(Document(),'add_comment'); print('Backend environment ready. No database operations performed.')"
    if ($LASTEXITCODE -ne 0) { throw 'Backend dependency verification failed.' }
} finally { $env:PYTHONPATH = $oldPath }
