import os
import sys
from pathlib import Path

import pytest

KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK))


@pytest.fixture(autouse=True)
def gecici_depo(tmp_path, monkeypatch):
    """Her test kendi ihbar deposunu kullanır (örnek kayıtlarla başlar)."""
    monkeypatch.setenv("TRIYAJ_DEPO", str(tmp_path / "kayitlar.json"))
    monkeypatch.delenv("TRIYAJ_HATA_SIMULASYONU", raising=False)
    # Testlerde istekler arası bekleme (ücretsiz katman sınırı) gereksiz.
    monkeypatch.setenv("LLM_ISTEK_ARALIGI", "0")
    yield
