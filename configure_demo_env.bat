@echo off
setlocal

echo This script configures the Windows environment variables read by the current app:
echo   BINANCE_DEMO_API_KEY
echo   BINANCE_DEMO_API_SECRET
echo.
echo Values are saved for the current Windows user. Administrator rights are not required.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$currentNames = @('BINANCE_DEMO_API_KEY', 'BINANCE_DEMO_API_SECRET');" ^
  "$oldNames = @('BINANCE_TESTNET_API_KEY', 'BINANCE_TESTNET_API_SECRET');" ^
  "$machineDemo = $currentNames | Where-Object { [Environment]::GetEnvironmentVariable($_, 'Machine') };" ^
  "if ($machineDemo) { Write-Warning ('Machine-level demo variables also exist: ' + ($machineDemo -join ', ') + '. User-level values saved by this script should take precedence in new terminals for this account.'); }" ^
  "$oldPresent = foreach ($name in $oldNames) { if ([Environment]::GetEnvironmentVariable($name, 'User') -or [Environment]::GetEnvironmentVariable($name, 'Machine') -or [Environment]::GetEnvironmentVariable($name, 'Process')) { $name } };" ^
  "if ($oldPresent) { Write-Warning ('Found old variables ignored by the current app: ' + ($oldPresent -join ', ') + '. The app now reads BINANCE_DEMO_API_KEY and BINANCE_DEMO_API_SECRET.'); }" ^
  "$key = Read-Host 'Enter Binance Spot Demo API key';" ^
  "$secretSecure = Read-Host 'Enter Binance Spot Demo API secret' -AsSecureString;" ^
  "$secretPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secretSecure);" ^
  "try { $secret = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($secretPtr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($secretPtr) }" ^
  "if ([string]::IsNullOrWhiteSpace($key) -or [string]::IsNullOrWhiteSpace($secret)) { throw 'API key and secret are required.' }" ^
  "[Environment]::SetEnvironmentVariable('BINANCE_DEMO_API_KEY', $key.Trim(), 'User');" ^
  "[Environment]::SetEnvironmentVariable('BINANCE_DEMO_API_SECRET', $secret.Trim(), 'User');" ^
  "Write-Host 'Binance Spot Demo environment variables were saved for the current Windows user.';" ^
  "Write-Host 'Saved names: BINANCE_DEMO_API_KEY, BINANCE_DEMO_API_SECRET';" ^
  "Write-Host 'Open a new terminal before running the app.'"

if not "%ERRORLEVEL%"=="0" (
    echo Failed to save environment variables.
    pause
    exit /b 1
)

pause
