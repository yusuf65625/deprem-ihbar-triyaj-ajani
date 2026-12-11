"""İhbar kayıt deposu (JSON dosyası) ve triyaj kuyrukları.

Gerçek bir sistemde bu bir veritabanı olurdu; ders projesi için tek dosyalık JSON
deposu yeterli ve sunumda içeriği kolayca gösterilebilir. İlk çalıştırmada
data/onceki_ihbarlar.json (anonim örnek ihbarlar) kopyalanarak başlatılır.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from .gazetteer import VERI_DIZINI

KUYRUKLAR = {
    "ACIL_MUDAHALE": "Enkaz / yaşam belirtisi / ağır sağlık: arama-kurtarma ekiplerine",
    "IHTIYAC": "Barınma, ısınma, gıda, su, giysi, elektrik, lojistik: yardım koordinasyonuna",
    "DOGRULANAMADI": "Adres eksik veya doğrulanamadı: gönüllü teyit ekibine",
    "MUKERRER": "Daha önce kaydedilmiş bir ihbarın tekrarı: ana kayda bağlanır",
    "ALAKASIZ": "İhbar değil (bilgi, bağış, bölge dışı vb.)",
}

_kilit = threading.Lock()


def _depo_yolu() -> Path:
    return Path(os.environ.get("TRIYAJ_DEPO", Path(VERI_DIZINI) / "kayitlar.json"))


def _ekip_yolu() -> Path:
    """Ekip durumu, ihbar deposunun yanında tutulur (kayitlar.json -> kayitlar_ekipler.json)."""
    depo = _depo_yolu()
    return depo.with_name(f"{depo.stem}_ekipler.json")


def depo_sifirla() -> None:
    """İhbar deposunu ve ekip durumunu örnek başlangıç verilerine döndürür."""
    shutil.copyfile(Path(VERI_DIZINI) / "onceki_ihbarlar.json", _depo_yolu())
    shutil.copyfile(Path(VERI_DIZINI) / "ekipler.json", _ekip_yolu())


def kayitlari_oku() -> list[dict]:
    yol = _depo_yolu()
    if not yol.exists():
        depo_sifirla()
    return json.loads(yol.read_text(encoding="utf-8"))


def _yaz(kayitlar, yol: Path | None = None) -> None:
    yol = yol or _depo_yolu()
    fd, gecici = tempfile.mkstemp(dir=yol.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(kayitlar, f, ensure_ascii=False, indent=1)
    os.replace(gecici, yol)


def ekip_durumu_oku() -> dict:
    """{"ekipler": [...], "bekleme": [...]} — yoksa data/ekipler.json'dan başlatılır."""
    yol = _ekip_yolu()
    if not yol.exists():
        shutil.copyfile(Path(VERI_DIZINI) / "ekipler.json", yol)
    return json.loads(yol.read_text(encoding="utf-8"))


def ekip_durumu_guncelle(degistir) -> dict:
    """Ekip durumunu kilit altında okur, `degistir(durum)` ile değiştirip yazar; dönüş değerini verir."""
    with _kilit:
        durum = ekip_durumu_oku()
        sonuc = degistir(durum)
        _yaz(durum, _ekip_yolu())
    return sonuc


def kayit_ekle(kayit: dict) -> dict:
    with _kilit:
        kayitlar = kayitlari_oku()
        sira = 1 + max((int(k["id"].split("-")[1]) for k in kayitlar), default=0)
        kayit = {"id": f"IHB-{sira:04d}", "zaman": datetime.now(timezone.utc).isoformat(timespec="seconds"), **kayit}
        kayitlar.append(kayit)
        _yaz(kayitlar)
    return kayit


def kayit_getir(ihbar_id: str) -> dict | None:
    return next((k for k in kayitlari_oku() if k["id"] == ihbar_id), None)


def tekrar_say(ihbar_id: str) -> int:
    """Bir ihbara MUKERRER olarak bağlanmış kayıtların sayısı."""
    return sum(1 for k in kayitlari_oku() if k.get("eslesen_ihbar_id") == ihbar_id and k.get("kuyruk") == "MUKERRER")
