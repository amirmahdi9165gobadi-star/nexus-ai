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
    $venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPython)) {
        throw "Development environment not found. Run .\scripts\install-dev.ps1 first."
    }
    & $venvPython -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)"
    Assert-NativeSuccess "The build requires Python 3.12 or newer"

    & $venvPython -m PyInstaller --clean --noconfirm nexus.spec
    Assert-NativeSuccess "PyInstaller failed"

    $executable = Join-Path $repoRoot "dist\NexusAI.exe"
    if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
        throw "PyInstaller exited successfully but dist\NexusAI.exe was not created."
    }
    $stream = [System.IO.File]::OpenRead($executable)
    try {
        $first = $stream.ReadByte()
        $second = $stream.ReadByte()
    }
    finally {
        $stream.Dispose()
    }
    if ($first -ne 0x4D -or $second -ne 0x5A) {
        throw "The generated file does not have a Windows executable (MZ) header."
    }

    $hash = Get-FileHash -LiteralPath $executable -Algorithm SHA256
    Write-Host "Windows executable created: $executable"
    Write-Host "Size: $((Get-Item -LiteralPath $executable).Length) bytes"
    Write-Host "SHA-256: $($hash.Hash)"
    Write-Host "This verifies the PE DOS header only; run the executable on Windows to smoke-test it."
}
finally {
    Pop-Location
}
