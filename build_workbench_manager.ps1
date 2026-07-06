$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

New-Item -ItemType Directory -Force -Path ".tmp\go-build", "bin" | Out-Null
$env:GOCACHE = (Resolve-Path ".tmp\go-build").Path

Push-Location "cmd\workbench-manager\frontend"
npm run build
Pop-Location

go build -tags "desktop,production" -ldflags="-H windowsgui" -o "bin\workbench-manager.exe" ".\cmd\workbench-manager"
Write-Host "Built bin\workbench-manager.exe"
