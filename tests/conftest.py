"""
Content Engine V1 — Pytest Configuration
"""

import os
import sys
from pathlib import Path

# Add src to path
src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

import pytest
from _pytest.config.argparsing import Parser


def pytest_addoption(parser: Parser) -> None:
    parser.addoption(
        "--live",
        action="store_true",
        default=False,
        help="Run live tests (requires LiteLLM proxy and API keys)",
    )


def pytest_configure(config):
    config.addinivalue_line("markers", "live: mark test as requiring live API")


# Fixed random seed for reproducibility
@pytest.fixture(autouse=True)
def fixed_seed():
    import random

    random.seed(42)


# Unset proxy environment variables to prevent httpx from parsing malformed NO_PROXY entries
# (e.g., "[::1]" causes "Invalid port: ':1]'" error in AsyncClient constructor)
@pytest.fixture(autouse=True)
def no_proxy_env():
    proxy_vars = [
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
    ]
    old_values = {var: os.environ.get(var) for var in proxy_vars}
    for var in proxy_vars:
        os.environ.pop(var, None)
    yield
    for var, val in old_values.items():
        if val is not None:
            os.environ[var] = val
        else:
            os.environ.pop(var, None)
