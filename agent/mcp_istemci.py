"""MCP istemcisi: sunucuyu stdio üzerinden başlatır, araçları keşfeder ve çağırır.

Ajan araçları hiçbir zaman doğrudan Python fonksiyonu olarak çağırmaz; her çağrı
MCP protokolü (JSON-RPC: tools/list, tools/call) üzerinden sunucuya gider.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

PROJE_KOKU = Path(__file__).resolve().parents[1]
ARAC_ZAMAN_ASIMI = float(os.environ.get("ARAC_ZAMAN_ASIMI", "30"))


@dataclass
class AracTanimi:
    ad: str
    aciklama: str
    girdi_semasi: dict

    def anthropic_bicimi(self) -> dict:
        """Claude Messages API'nin beklediği araç tanımı."""
        return {"name": self.ad, "description": self.aciklama, "input_schema": self.girdi_semasi}


@dataclass
class AracSonucu:
    basarili: bool
    veri: Any  # başarılıysa sözlük/metin
    hata: str | None
    sure_ms: int

    def model_icin_metin(self, azami: int = 6000) -> str:
        if not self.basarili:
            return f"HATA: {self.hata}"
        metin = self.veri if isinstance(self.veri, str) else json.dumps(self.veri, ensure_ascii=False)
        return metin if len(metin) <= azami else metin[:azami] + " …(kısaltıldı)"


class MCPIstemci:
    """`async with MCPIstemci() as mcp:` biçiminde kullanılır."""

    def __init__(self, sunucu_modulu: str = "server.triyaj_server", log_dosyasi: Path | None = None):
        # Alt sürece yalnızca gerekli ortam değişkenleri aktarılır (API anahtarı aktarılmaz).
        env = {k: v for k, v in os.environ.items() if k.startswith(("TRIYAJ_", "PYTHON"))}
        log = log_dosyasi or (PROJE_KOKU / "logs" / "mcp_sunucu.log")
        log.parent.mkdir(exist_ok=True)
        self._transport = StdioTransport(
            command=sys.executable,
            args=["-m", sunucu_modulu],
            cwd=str(PROJE_KOKU),
            env=env,
            log_file=log,
        )
        self._client = Client(self._transport)
        self.araclar: list[AracTanimi] = []

    async def __aenter__(self) -> "MCPIstemci":
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *exc) -> None:
        await self._client.__aexit__(*exc)

    async def araclari_kesfet(self) -> list[AracTanimi]:
        """tools/list çağrısı: sunucunun sunduğu araçları ve JSON şemalarını alır."""
        sonuc = await self._client.list_tools()
        self.araclar = [
            AracTanimi(ad=t.name, aciklama=(t.description or "").strip(), girdi_semasi=t.input_schema)
            for t in sonuc
        ]
        return self.araclar

    async def cagir(self, ad: str, argumanlar: dict) -> AracSonucu:
        """tools/call çağrısı. Hiçbir durumda istisna fırlatmaz; hatayı AracSonucu içinde döndürür."""
        bas = time.perf_counter()
        if ad not in {a.ad for a in self.araclar}:
            return AracSonucu(False, None, f"'{ad}' adında bir araç yok. Mevcut araçlar: {[a.ad for a in self.araclar]}", 0)
        try:
            r = await asyncio.wait_for(
                self._client.call_tool(ad, argumanlar, raise_on_error=False), timeout=ARAC_ZAMAN_ASIMI
            )
        except asyncio.TimeoutError:
            return AracSonucu(False, None, f"Araç {ARAC_ZAMAN_ASIMI:.0f} sn içinde yanıt vermedi (zaman aşımı).", self._ms(bas))
        except Exception as e:  # bağlantı kopması vb.
            return AracSonucu(False, None, f"MCP çağrısı başarısız: {type(e).__name__}: {e}", self._ms(bas))
        metin = "\n".join(getattr(c, "text", "") for c in r.content)
        if r.is_error:
            return AracSonucu(False, None, metin or "Bilinmeyen araç hatası", self._ms(bas))
        veri = r.structured_content if r.structured_content is not None else metin
        if isinstance(veri, dict) and set(veri) == {"result"}:  # FastMCP sarmalı
            veri = veri["result"]
        return AracSonucu(True, veri, None, self._ms(bas))

    @staticmethod
    def _ms(bas: float) -> int:
        return int((time.perf_counter() - bas) * 1000)
