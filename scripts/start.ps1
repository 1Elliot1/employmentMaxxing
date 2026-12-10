# EmploymentMaxxing launcher for Windows. Double-click start.bat, which runs this file.
#
# What it does:
#   1. Checks for "uv", the free tool that installs Python and EmploymentMaxxing's parts.
#      If uv is missing it shows the official install command and asks before running it
#      (the answer defaults to No, and nothing is installed without a keyboard to answer).
#   2. Starts EmploymentMaxxing and opens it in your browser.
# Safe to run again: if EmploymentMaxxing is already running, it just opens your browser.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

$UvInstallCommand = 'powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
$UvHelpUrl = 'https://docs.astral.sh/uv/getting-started/installation/'

function Find-Uv {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        return $true
    }
    $candidates = @()
    # Environment variables, not $HOME: uv's installer uses USERPROFILE, and tests can point it elsewhere.
    foreach ($base in @($env:USERPROFILE, $env:HOME)) {
        if ($base) {
            $candidates += (Join-Path $base '.local\bin')
            $candidates += (Join-Path $base '.cargo\bin')
        }
    }
    foreach ($dir in $candidates) {
        if (Test-Path -LiteralPath (Join-Path $dir 'uv.exe')) {
            $env:PATH = "$dir;$env:PATH"
            return $true
        }
    }
    return $false
}

if (-not (Find-Uv)) {
    Write-Host 'EmploymentMaxxing needs a free tool called uv. It installs Python and everything else the app needs.'
    Write-Host 'The official install command is:'
    Write-Host ''
    Write-Host "    $UvInstallCommand"
    Write-Host ''
    $answer = 'n'
    if ([Console]::IsInputRedirected -or -not [Environment]::UserInteractive) {
        Write-Host '(No keyboard input is available, so nothing will be installed.)'
    }
    else {
        $answer = Read-Host 'Run it now? [y/N]'
    }
    if ($answer -match '^(y|yes)$') {
        powershell -NoProfile -ExecutionPolicy ByPass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
        if (-not (Find-Uv)) {
            Write-Host "uv was installed, but this window can't see it yet. Close this window and run the launcher again."
            exit 1
        }
    }
    else {
        Write-Host 'Not installing uv. To install it yourself, run the command above in PowerShell, then start'
        Write-Host "EmploymentMaxxing again. More help: $UvHelpUrl"
        exit 1
    }
}

& uv run employmentmaxxing serve --open @args
exit $LASTEXITCODE
