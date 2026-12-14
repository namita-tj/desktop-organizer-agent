import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def _fresh_table_cache():
    """Every test starts with an empty table-rag ingestion cache."""
    from src.tables import clear_cache

    clear_cache()
    yield
    clear_cache()
