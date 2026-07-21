param(
    [switch]$Dev
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $RepoRoot
try {
    $syncArgs = @("sync", "--locked", "--extra", "full")
    if ($Dev) {
        $syncArgs += @("--group", "dev")
    }
    else {
        $syncArgs += "--no-dev"
    }
    & uv @syncArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}
