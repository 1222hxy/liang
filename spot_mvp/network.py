import os

DEAD_LOCAL_PROXY = "127.0.0.1:9"
PROJECT_LOCAL_PROXY = "http://127.0.0.1:7897"
PROXY_ENV_NAMES = (
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "https_proxy",
    "http_proxy",
    "all_proxy",
)


def ensure_binance_no_proxy() -> None:
    if not _has_dead_local_proxy():
        return

    for name in PROXY_ENV_NAMES:
        if os.environ.get(name):
            os.environ[name] = PROJECT_LOCAL_PROXY


def _has_dead_local_proxy() -> bool:
    proxy_values = [os.environ.get(name) for name in PROXY_ENV_NAMES]
    return any(value and DEAD_LOCAL_PROXY in value for value in proxy_values)
