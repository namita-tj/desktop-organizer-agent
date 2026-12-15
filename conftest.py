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


@pytest.fixture(autouse=True)
def _isolated_idp_memory(tmp_path, monkeypatch):
    """Tests never read or write the real vendor/label memory."""
    import src.idp_memory
    from extractors import engine

    monkeypatch.setattr(src.idp_memory, "MEMORY_PATH", tmp_path / "idp_memory.json")
    monkeypatch.setattr(engine, "LEARNED_LABELS", {})
