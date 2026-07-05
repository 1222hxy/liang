@echo off
setlocal

net session >nul 2>&1
if not "%ERRORLEVEL%"=="0" (
    echo This script must be run as Administrator.
    echo Right-click this file and choose "Run as administrator".
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$key = Read-Host 'Enter Binance Spot Testnet API key';" ^
  "$secretSecure = Read-Host 'Enter Binance Spot Testnet API secret' -AsSecureString;" ^
  "$secretPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secretSecure);" ^
  "try { $secret = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($secretPtr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($secretPtr) }" ^
  "if ([string]::IsNullOrWhiteSpace($key) -or [string]::IsNullOrWhiteSpace($secret)) { throw 'API key and secret are required.' }" ^
  "[Environment]::SetEnvironmentVariable('BINANCE_TESTNET_API_KEY', $key.Trim(), 'Machine');" ^
  "[Environment]::SetEnvironmentVariable('BINANCE_TESTNET_API_SECRET', $secret, 'Machine');" ^
  "Write-Host 'Binance Spot Testnet environment variables were saved for this machine.';" ^
  "Write-Host 'Open a new terminal before running the app.'"

if not "%ERRORLEVEL%"=="0" (
    echo Failed to save environment variables.
    pause
    exit /b 1
)

pause
