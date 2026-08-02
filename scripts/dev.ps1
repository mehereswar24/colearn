# Start CoLearn dev servers: FastAPI on :8020, Next.js on :3000.
# Usage: scripts\dev.ps1   (Ctrl+C stops both)
$repo = Split-Path -Parent $PSScriptRoot

$backend = Start-Process -PassThru -NoNewWindow -WorkingDirectory (Join-Path $repo "backend") `
  -FilePath (Join-Path $repo ".venv\Scripts\python.exe") `
  -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8020", "--reload"

$frontend = Start-Process -PassThru -NoNewWindow -WorkingDirectory (Join-Path $repo "frontend") `
  -FilePath "npm.cmd" -ArgumentList "run", "dev"

Write-Host "backend :8020 (pid $($backend.Id)) | frontend :3100 (pid $($frontend.Id))"
Write-Host "Open http://localhost:3100"
try {
  Wait-Process -Id $backend.Id, $frontend.Id
} finally {
  foreach ($p in @($backend, $frontend)) {
    if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
  }
}
