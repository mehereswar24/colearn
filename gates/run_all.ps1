# CoLearn local gates — run before every commit that touches backend logic.
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$py = Join-Path $repo ".venv\Scripts\python.exe"

Write-Host "== gate: unit tests ==" -ForegroundColor Cyan
& $py -m pytest (Join-Path $repo "backend\tests") -q
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "== gate: matching eval (frozen corpus) ==" -ForegroundColor Cyan
& $py (Join-Path $repo "scripts\eval_matching.py")
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "ALL GATES PASS" -ForegroundColor Green
