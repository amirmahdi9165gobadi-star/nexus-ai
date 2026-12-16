[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot

function Assert-NativeSuccess([string]$Message) {
    if ($LASTEXITCODE -ne 0) {
        throw "$Message (exit code $LASTEXITCODE)."
    }
}

try {
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
        throw "Python Launcher 'py' was not found. Install Python 3.12+ from python.org and enable the launcher."
    }
    & py -3.12 --version
    Assert-NativeSuccess "Python 3.12 is required"

    $venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPython)) {
        & py -3.12 -m venv (Join-Path $repoRoot ".venv")
        Assert-NativeSuccess "Could not create the local virtual environment"
    }
    & $venvPython -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)"
    Assert-NativeSuccess "The existing .venv does not use Python 3.12 or newer; remove .venv and retry"

    & $venvPython -m pip install --upgrade pip
    Assert-NativeSuccess "Could not upgrade pip"
    & $venvPython -m pip install -e ".[dev]"
    Assert-NativeSuccess "Could not install NEXUS AI and development dependencies"

    Write-Host "Development environment ready. Start NEXUS AI with: .\.venv\Scripts\python.exe -m nexus.main"
}
finally {
    Pop-Location
}
