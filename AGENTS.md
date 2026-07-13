# Agent Instructions

- Always use the project virtual environment before running Python commands.
- On Windows, prefer `.\.venv\Scripts\python.exe` for commands and scripts.
- Install dependencies with `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
- Keep dependency declarations in `requirements.txt`.
- This project targets live trading as its eventual goal, but DEFAULTS to simulated/demo trading. Exchange access MUST go through a swappable exchange-adapter boundary (Binance is the first adapter; other exchanges may be added later) and support demo/live/backtest switching — never hardcode demo or Binance into upper layers. (Scope explicitly widened by the user on 2026-07-09.)
- Live trading (mainnet endpoints, real API keys, real orders) is OFF by default and must stay gated behind explicit configuration, a live-mode confirmation, and safety rails. Do not connect to mainnet or place real orders unless the user explicitly enables it.
- `liang/backtest/engine/runtime/` remains Liang's standard strategy runtime and active product path. `docs/system-design/14-runtime-platform-transition.md` is a frozen future alternative-base/reference document only; do not begin a NautilusTrader migration or let it override current architecture unless the user explicitly reopens that work.
- Do not commit API keys, secrets, `.env`, logs, caches, or virtual environment files.
