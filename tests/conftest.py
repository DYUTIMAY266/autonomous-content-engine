"""
Content Engine V1 — Pytest Configuration
"""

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
