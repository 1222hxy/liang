$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

New-Item -ItemType Directory -Force -Path ".tmp\go-build", "bin" | Out-Null
$env:GOCACHE = (Resolve-Path ".tmp\go-build").Path

if (-not $env:GOPROXY) {
    $env:GOPROXY = "https://goproxy.cn,direct"
}

go build -o "bin\l1-parquet.exe" ".\cmd\l1-parquet"
Write-Host "Built bin\l1-parquet.exe"
