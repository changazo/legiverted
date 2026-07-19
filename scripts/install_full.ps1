param(
    [switch]$Dev
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $RepoRoot
try {
    $syncArgs = @("sync", "--extra", "ocr")
    if ($Dev) {
        $syncArgs += @("--group", "dev")
    }
    else {
        $syncArgs += "--no-dev"
    }
    & uv @syncArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    & uv pip install -r requirements/docling.txt
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}
