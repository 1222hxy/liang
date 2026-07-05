# Liang

Python project for simulated Binance trading experiments using `python-binance`.

This repository is intended for paper trading and Binance testnet workflows only. Do not connect it to a live Binance account or commit API keys.

## Setup

Create and use the project virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use the virtual environment Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Dependencies

- `python-binance`

## Safety Notes

- Use simulated trading or Binance testnet only.
- Keep credentials in local environment variables or an untracked `.env` file.
- Never commit secrets, account identifiers, or generated private logs.
