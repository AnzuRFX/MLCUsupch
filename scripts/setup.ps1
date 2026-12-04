# Собирает .venv из requirements.txt. Python 3.12 скачивает uv, если его нет.
# В requirements.txt есть pyarrow: через него pandas читает и пишет parquet.
$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$UvDir = Join-Path $env:USERPROFILE '.local\bin'
if (Test-Path (Join-Path $UvDir 'uv.exe')) {
    $env:Path = "$UvDir;$env:Path"
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host 'Ставлю uv...'
    irm https://astral.sh/uv/install.ps1 | iex
    $env:Path = "$UvDir;$env:Path"
}

uv python install 3.12
uv venv .venv --python 3.12
uv pip install -r requirements.txt --python .venv

Write-Host ''
Write-Host 'Окружение готово. Активация в PowerShell:'
Write-Host '  .venv\Scripts\Activate.ps1'
