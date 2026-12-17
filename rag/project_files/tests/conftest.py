"""Shared pytest configuration for the FactoryPulse V0.4 test suite."""
import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))


@pytest.fixture(scope="session")
def project_dir() -> Path:
    return PROJECT_DIR
