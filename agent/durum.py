"""Görev durumu (state management): plan, çağrılan araçlar, sonuçlar, hatalar."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class AdimKaydi:
    tur: int
    arac: str
    argumanlar: dict
    basarili: bool
    sonuc: Any = None
    hata: str | None = None
    sure_ms: int = 0


@dataclass
class GorevDurumu:
    istek: str
    plan: dict | None = None
    adimlar: list[AdimKaydi] = field(default_factory=list)
    tur_sayisi: int = 0
    ardisik_hata: dict[str, int] = field(default_factory=dict)
    kontrol_yapildi: bool = False
    nihai_yanit: str = ""
    bitis_nedeni: str = ""  # tamamlandi | azami_tur | llm_hatasi
    llm_hata_kodu: int | None = None  # llm_hatasi ise HTTP kodu (429 kota, 401 anahtar...)
    # Her aracın son başarılı sonucu: ajanın "şu an ne biliyorum" özeti
    bulgular: dict[str, Any] = field(default_factory=dict)

    def adim_ekle(self, kayit: AdimKaydi) -> None:
        self.adimlar.append(kayit)
        if kayit.basarili:
            self.ardisik_hata[kayit.arac] = 0
            self.bulgular[kayit.arac] = kayit.sonuc
        else:
            self.ardisik_hata[kayit.arac] = self.ardisik_hata.get(kayit.arac, 0) + 1

    @property
    def cagrilan_araclar(self) -> list[str]:
        """Çağrı sırasıyla araç adları (tekrarlar dahil)."""
        return [a.arac for a in self.adimlar]

    @property
    def basarili_araclar(self) -> set[str]:
        return {a.arac for a in self.adimlar if a.basarili}

    @property
    def hata_sayisi(self) -> int:
        return sum(1 for a in self.adimlar if not a.basarili)

    def kayit_kimlikleri(self) -> list[str]:
        return [a.sonuc["ihbar_id"] for a in self.adimlar if a.basarili and a.arac == "ihbar_kaydet" and isinstance(a.sonuc, dict)]

    def ozet(self) -> dict:
        return {
            "istek": self.istek,
            "plan": self.plan,
            "tur_sayisi": self.tur_sayisi,
            "cagrilan_araclar": self.cagrilan_araclar,
            "hata_sayisi": self.hata_sayisi,
            "kayitlar": self.kayit_kimlikleri(),
            "bitis_nedeni": self.bitis_nedeni,
            "llm_hata_kodu": self.llm_hata_kodu,
            "adimlar": [asdict(a) for a in self.adimlar],
            "nihai_yanit": self.nihai_yanit,
        }
