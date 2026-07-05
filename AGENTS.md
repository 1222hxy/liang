# Agent Instructions

- Always use the project virtual environment before running Python commands.
- On Windows, prefer `.\.venv\Scripts\python.exe` for commands and scripts.
- Install dependencies with `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
- Keep dependency declarations in `requirements.txt`.
- This project is for simulated trading and Binance testnet workflows only.
- Do not add live trading, mainnet order execution, or real-account integration unless the user explicitly changes the project scope.
- Do not commit API keys, secrets, `.env`, logs, caches, or virtual environment files.
