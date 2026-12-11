"""Testler için API çağırmayan sahte LLM.

Gerçek Claude yanıtlarının biçimini taklit eder (content blokları + stop_reason).
`politika` fonksiyonu konuşma geçmişine (araç sonuçları dahil) bakarak bir sonraki
yanıtı üretir; böylece ajan döngüsünün ara sonuçlara göre davranışı API'siz test edilir.
"""

from __future__ import annotations

import itertools
import json
from types import SimpleNamespace

_sayac = itertools.count(1)


def metin(t: str):
    return SimpleNamespace(type="text", text=t)


def arac(ad: str, girdi: dict):
    return SimpleNamespace(type="tool_use", id=f"toolu_{next(_sayac)}", name=ad, input=girdi)


def yanit(*bloklar):
    stop = "tool_use" if any(b.type == "tool_use" for b in bloklar) else "end_turn"
    return SimpleNamespace(content=list(bloklar), stop_reason=stop)


def son_sonuclar(mesajlar: list) -> dict[str, dict]:
    """Son kullanıcı mesajındaki araç sonuçları: {araç_adı: {"hata": bool, "veri": ...}}."""
    if not mesajlar or mesajlar[-1]["role"] != "user" or not isinstance(mesajlar[-1]["content"], list):
        return {}
    adlar = {b.id: b.name for b in mesajlar[-2]["content"] if getattr(b, "type", "") == "tool_use"}
    sonuc = {}
    for r in mesajlar[-1]["content"]:
        icerik = r["content"]
        try:
            veri = json.loads(icerik)
        except (json.JSONDecodeError, TypeError):
            veri = icerik
        sonuc[adlar[r["tool_use_id"]]] = {"hata": r["is_error"], "veri": veri}
    return sonuc


class SahteLLM:
    def __init__(self, politika, plan: dict | None = None):
        self.politika = politika
        self.plan = plan
        self.cagri_sayisi = 0
        self.toplam_girdi = self.toplam_cikti = 0

    async def plan_olustur(self, sistem, istek, sema):
        assert "enum" in sema["properties"]["adimlar"]["items"]["properties"]["arac"]
        return self.plan

    async def adim(self, sistem, mesajlar, araclar):
        self.cagri_sayisi += 1
        return self.politika(mesajlar, self.cagri_sayisi)
