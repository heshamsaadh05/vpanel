$ErrorActionPreference = 'Stop'

$Python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    throw 'Python environment not found. Create .venv and install requirements.txt first.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    & $Python -m uvicorn panel.app:app --host 127.0.0.1 --port 8766
    if ($LASTEXITCODE -ne 0) {
        throw "Madar exited with code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
