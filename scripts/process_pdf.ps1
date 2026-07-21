param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$InputPdf,

    [Parameter(Mandatory = $true, Position = 1)]
    [string]$OutputRoot,

    [Parameter(Position = 2)]
    [ValidateSet("fast", "standard", "academic", "strict-citation")]
    [string]$Profile = "strict-citation"
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ResolvedInput = (Resolve-Path $InputPdf).Path
if ([System.IO.Path]::IsPathRooted($OutputRoot)) {
    $ResolvedOutput = [System.IO.Path]::GetFullPath($OutputRoot)
}
else {
    $ResolvedOutput = [System.IO.Path]::GetFullPath((Join-Path (Get-Location).Path $OutputRoot))
}

& uv --project $RepoRoot run --locked legiverted process `
    $ResolvedInput `
    --output-root $ResolvedOutput `
    --profile $Profile `
    --json
exit $LASTEXITCODE
