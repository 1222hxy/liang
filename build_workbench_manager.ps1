$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

New-Item -ItemType Directory -Force -Path ".tmp\go-build", "bin" | Out-Null
$env:GOCACHE = (Resolve-Path ".tmp\go-build").Path

# Use a reachable module mirror so dependencies (e.g. the tray library) resolve
# even when proxy.golang.org is blocked. Respect an existing GOPROXY if set.
if (-not $env:GOPROXY) {
    $env:GOPROXY = "https://goproxy.cn,direct"
}

go build -o "bin\l1-parquet.exe" ".\cmd\l1-parquet"
Write-Host "Built bin\l1-parquet.exe"

Push-Location "cmd\workbench-manager\frontend"
npm run build
Pop-Location

go build -tags "desktop,production" -ldflags="-H windowsgui" -o "bin\workbench-manager.exe" ".\cmd\workbench-manager"
Write-Host "Built bin\workbench-manager.exe"
