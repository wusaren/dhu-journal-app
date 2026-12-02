param(
    [switch]$ValidateOnly,
    [switch]$Replay,
    [switch]$Decisions,
    [switch]$Multiturn,
    [switch]$ReleaseGate,
    [switch]$MemoryGate,
    [switch]$AcceptanceGate,
    [switch]$ScopeHoldout,
    [switch]$TaskMemory,
    [switch]$FreshCases,
    [switch]$VerboseSdk,
    [string[]]$Case,
    [string]$PythonPath,
    [string]$CoreSitePackages,
    [string]$Output
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if ($Multiturn -and $ReleaseGate) {
    throw 'Choose either -Multiturn or -ReleaseGate.'
}
if ($MemoryGate -and ($Replay -or $Decisions -or $Multiturn -or $ReleaseGate)) {
    throw 'Use -MemoryGate without other evaluation modes.'
}
if ($AcceptanceGate -and ($Replay -or $Decisions -or $Multiturn -or $ReleaseGate -or $MemoryGate)) {
    throw 'Use -AcceptanceGate without other evaluation modes.'
}
if ($ScopeHoldout -and ($Replay -or $Decisions -or $Multiturn -or $ReleaseGate -or $MemoryGate -or $AcceptanceGate)) {
    throw 'Use -ScopeHoldout without other evaluation modes.'
}
if ($FreshCases -and -not $ScopeHoldout) {
    throw 'Use -FreshCases with -ScopeHoldout.'
}
if ($TaskMemory -and ($Replay -or $Decisions -or $Multiturn -or $ReleaseGate -or $MemoryGate -or $AcceptanceGate -or $ScopeHoldout)) {
    throw 'Use -TaskMemory without other evaluation modes.'
}
if ($Multiturn -or $ReleaseGate -or $ScopeHoldout -or $TaskMemory) {
    $Decisions = $true
}
if ($Replay -and $ValidateOnly) {
    throw 'Choose either -Replay or -ValidateOnly.'
}
if ($Replay -and $Decisions) {
    throw 'Choose either -Replay or -Decisions.'
}
if (-not $PythonPath) {
    $PythonPath = if ($Replay -or $Decisions -or $MemoryGate -or $AcceptanceGate) { Join-Path $root '.venv-agent-tests\Scripts\python.exe' } else {
        Join-Path $root '.uv-python\cpython-3.11.15-windows-x86_64-none\python.exe'
    }
}
if (-not $CoreSitePackages) {
    $CoreSitePackages = Join-Path $env:USERPROFILE 'Downloads\setup_scripts_windows\setup_scripts_windows\agent-studio\backend\.venv\Lib\site-packages'
}
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Python was not found. Specify -PythonPath with your Core environment Python executable.'
}

$oldPythonPath = $env:PYTHONPATH
$oldEncoding = $env:PYTHONIOENCODING
$promptedKey = $false
try {
    if (Test-Path -LiteralPath $CoreSitePackages -PathType Container) {
        $env:PYTHONPATH = $CoreSitePackages
    } else {
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    }
    $env:PYTHONIOENCODING = 'utf-8'
    $script = if ($Replay -or $MemoryGate -or $AcceptanceGate) { 'evaluate_agent_replay.py' } elseif ($Decisions) {
        'evaluate_agent_decisions.py'
    } else { 'evaluate_agent_semantics.py' }
    $arguments = @('-B', (Join-Path $root "backend\scripts\$script"))
    if ($Multiturn) {
        $arguments += @('--suite', 'multiturn')
    } elseif ($ReleaseGate) {
        $arguments += @('--suite', 'release_gate')
    } elseif ($ScopeHoldout) {
        $arguments += @('--suite', $(if ($FreshCases) { 'scope_recheck' } else { 'scope_holdout' }))
    } elseif ($TaskMemory) {
        $arguments += @('--suite', 'task_memory')
    } elseif ($MemoryGate) {
        $arguments += @('--suite', 'memory_gate')
    } elseif ($AcceptanceGate) {
        $arguments += @('--suite', 'acceptance_gate')
    }
    if (-not $VerboseSdk) {
        $arguments += '--quiet'
    }
    if ($ValidateOnly) {
        $arguments += '--validate-only'
    } elseif (-not ($Replay -or $MemoryGate -or $AcceptanceGate -or $TaskMemory) -and -not ($env:DASHSCOPE_API_KEY -or $env:BAILIAN_API_KEY -or $env:API_KEY)) {
        Write-Host 'This evaluation calls the model API and may incur charges. Paper tools are simulated.'
        $secret = Read-Host 'Enter DashScope API Key (hidden)' -AsSecureString
        $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
        try {
            $env:DASHSCOPE_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
            $promptedKey = $true
        } finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        }
    }
    foreach ($id in $Case) {
        $arguments += @('--case', $id)
    }
    if ($Output) {
        $arguments += @('--output', $Output)
    }
    if ($ValidateOnly) {
        Write-Host 'Mode: case validation only; no model calls.'
    } elseif ($MemoryGate) {
        Write-Host 'Mode: offline Agent memory release gate; no model calls or production services.'
    } elseif ($AcceptanceGate) {
        Write-Host 'Mode: offline Word, batch and PDF acceptance; no external model, MinerU or production services.'
    } elseif ($Replay) {
        Write-Host 'Mode: offline conversation replay; no API key or running services required.'
    } elseif ($Decisions) {
        Write-Host 'Mode: live Qwen decisions through isolated Agent routes; synthetic conversations only.'
    } else {
        Write-Host 'Mode: real model with simulated business tools.'
    }
    & $PythonPath @arguments
    $result = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $oldPythonPath
    $env:PYTHONIOENCODING = $oldEncoding
    if ($promptedKey) {
        Remove-Item Env:DASHSCOPE_API_KEY -ErrorAction SilentlyContinue
    }
}
exit $result
