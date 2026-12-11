"""Ekip atama: sınırlı kapasiteli arama-kurtarma / sağlık / lojistik ekiplerini ihbarlara atar.

Kurallar (sunucuda uygulanır):
* Yalnızca ACIL_MUDAHALE ve IHTIYAC kuyruğundaki ihbarlara ekip atanır.
* Gereken ekip türü ihbarın kuyruğundan ve kategorilerinden çıkar (enkaz -> arama_kurtarma,
  sağlık -> saglik, diğer ihtiyaçlar -> lojistik).
* Önce ihbarın ilçesindeki boş ekip aranır. Yoksa araç karar VERMEZ: 'kapasite_dolu' durumu,
  yerel ekiplerin doluluğu ve en yakın boş alternatif ekipler (mesafe, tahmini varış) döner.
  Başka bölgeden ekip çekmek mi, bekleme listesine almak mı? Bu kararı ajan verir.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

from . import kayit as _kayit
from .gazetteer import gazetteer

EKIP_TURLERI = {
    "arama_kurtarma": "Enkaz altında kalanlar için arama-kurtarma",
    "saglik": "Yaralı / hasta için sağlık ekibi",
    "lojistik": "Barınma, ısınma, gıda, su, giysi, elektrik ihtiyaçları için lojistik",
}
ARAMA_KATEGORILERI = {"Enkaz Kaldirma", "Arama Ekipmani"}
ORTALAMA_HIZ_KMSA = 40  # yıkım bölgesinde ortalama araç hızı
HAZIRLIK_DK = 10
ALTERNATIF_SAYISI = 3


def gerekli_ekip_turu(kayit: dict) -> str:
    kategoriler = set(kayit.get("kategoriler") or [])
    if kayit.get("kuyruk") == "ACIL_MUDAHALE":
        if kategoriler & ARAMA_KATEGORILERI or "Saglik" not in kategoriler:
            return "arama_kurtarma"
        return "saglik"
    return "saglik" if kategoriler == {"Saglik"} else "lojistik"


def _mesafe_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Haversine: iki koordinat arasındaki kuş uçuşu mesafe."""
    r = 6371.0
    f1, f2 = math.radians(a[0]), math.radians(b[0])
    df, dl = f2 - f1, math.radians(b[1] - a[1])
    h = math.sin(df / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _ilce_merkezi(il: str, ilce: str) -> tuple[float, float] | None:
    adaylar = gazetteer().ilce_adaylari(ilce, il)
    return tuple(adaylar[0].merkez) if adaylar else gazetteer().il_merkezi(il)


def _bos(ekip: dict) -> int:
    return ekip["kapasite"] - ekip.get("harici_gorev", 0) - len(ekip["gorevler"])


def _ekip_ozeti(ekip: dict, hedef: tuple[float, float] | None) -> dict:
    ozet = {"ekip_id": ekip["id"], "ad": ekip["ad"], "il": ekip["il"], "ilce": ekip["ilce"],
            "bos_kapasite": max(_bos(ekip), 0), "kapasite": ekip["kapasite"]}
    konum = _ilce_merkezi(ekip["il"], ekip["ilce"])
    if hedef and konum:
        km = _mesafe_km(konum, hedef)
        ozet["mesafe_km"] = round(km, 1)
        ozet["tahmini_varis_dk"] = int(round(HAZIRLIK_DK + km / ORTALAMA_HIZ_KMSA * 60))
    return ozet


def _ihbar_konumu(k: dict) -> tuple[float, float] | None:
    if k.get("koordinat"):
        return tuple(k["koordinat"])
    if k.get("il") and k.get("ilce"):
        return _ilce_merkezi(k["il"], k["ilce"])
    return None


def _atanmis_ekip(durum: dict, ihbar_id: str) -> dict | None:
    return next((e for e in durum["ekipler"] if ihbar_id in e["gorevler"]), None)


def ekip_ata(ihbar_id: str, ekip_id: str | None = None, beklemeye_al: bool = False) -> dict:
    """Ayrıntılar modül açıklamasında. Geçersiz istekte ValueError fırlatır."""
    k = _kayit.kayit_getir(ihbar_id)
    if k is None:
        raise ValueError(f"{ihbar_id} kimlikli bir ihbar bulunamadı. Önce ihbar_kaydet ile kaydedin.")
    if k["kuyruk"] not in ("ACIL_MUDAHALE", "IHTIYAC"):
        ek = ""
        if k["kuyruk"] == "MUKERRER" and k.get("eslesen_ihbar_id"):
            ek = f" Bu ihbar {k['eslesen_ihbar_id']} ile mükerrer; ekip ana ihbara atanır."
        raise ValueError(f"Yalnızca ACIL_MUDAHALE ve IHTIYAC kuyruğundaki ihbarlara ekip atanır ({ihbar_id}: {k['kuyruk']}).{ek}")
    if ekip_id and beklemeye_al:
        raise ValueError("ekip_id ve beklemeye_al birlikte verilemez: ya bir ekip seçin ya da bekleme listesine alın.")

    tur = gerekli_ekip_turu(k)
    hedef = _ihbar_konumu(k)
    ihbar = {"ihbar_id": ihbar_id, "kuyruk": k["kuyruk"], "aciliyet": k["aciliyet"], "il": k.get("il"), "ilce": k.get("ilce")}

    def islem(durum: dict) -> dict:
        mevcut = _atanmis_ekip(durum, ihbar_id)
        if mevcut:
            return {"atandi": True, "durum": "zaten_atanmis", "ihbar": ihbar, "ekip": _ekip_ozeti(mevcut, hedef)}
        bekleyen = next((b for b in durum["bekleme"] if b["ihbar_id"] == ihbar_id), None)

        if beklemeye_al:
            if bekleyen is None:
                bekleyen = {**ihbar, "ekip_turu": tur, "zaman": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                durum["bekleme"].append(bekleyen)
            ayni = [b for b in durum["bekleme"] if b["ekip_turu"] == tur and b.get("ilce") == k.get("ilce")]
            return {"atandi": False, "durum": "beklemede", "ihbar": ihbar, "ekip_turu": tur,
                    "bekleme_sirasi": ayni.index(bekleyen) + 1,
                    "aciklama": f"{k.get('ilce')} ilçesindeki {tur} ekibi boşaldığında sıradaki ihbar olarak atanacak."}

        if ekip_id:
            ekip = next((e for e in durum["ekipler"] if e["id"] == ekip_id), None)
            if ekip is None:
                raise ValueError(f"{ekip_id} kimlikli ekip yok.")
            if ekip["tur"] != tur:
                raise ValueError(f"{ekip_id} bir {ekip['tur']} ekibi; bu ihbar {tur} ekibi gerektiriyor.")
            if _bos(ekip) <= 0:
                raise ValueError(f"{ekip_id} dolu (kapasite {ekip['kapasite']}). Başka bir alternatif seçin veya beklemeye alın.")
        else:
            yerel = [e for e in durum["ekipler"] if e["tur"] == tur and e["il"] == k.get("il") and e["ilce"] == k.get("ilce")]
            bos_yerel = sorted((e for e in yerel if _bos(e) > 0), key=lambda e: -_bos(e))
            if not bos_yerel:
                alternatifler = sorted(
                    (_ekip_ozeti(e, hedef) for e in durum["ekipler"] if e["tur"] == tur and e not in yerel and _bos(e) > 0),
                    key=lambda o: o.get("mesafe_km", 1e9),
                )[:ALTERNATIF_SAYISI]
                return {
                    "atandi": False, "durum": "kapasite_dolu", "ihbar": ihbar, "ekip_turu": tur,
                    "yerel_ekipler": [_ekip_ozeti(e, hedef) for e in yerel],
                    "alternatifler": alternatifler,
                    "secenekler": "Başka bölgeden ekip için ekip_id ile tekrar çağırın; "
                                  "bekleme listesi için beklemeye_al=true verin.",
                }
            ekip = bos_yerel[0]

        ekip["gorevler"].append(ihbar_id)
        if bekleyen is not None:
            durum["bekleme"].remove(bekleyen)
        ozet = _ekip_ozeti(ekip, hedef)
        return {"atandi": True, "durum": "atandi", "ihbar": ihbar, "ekip_turu": tur, "ekip": ozet,
                "bolge_disi_destek": (ekip["il"], ekip["ilce"]) != (k.get("il"), k.get("ilce"))}

    return _kayit.ekip_durumu_guncelle(islem)


def ekip_ozeti() -> dict:
    """Ekip türü bazında toplam / dolu kapasite ve bekleme listesi uzunluğu."""
    durum = _kayit.ekip_durumu_oku()
    ozet: dict[str, dict] = {}
    for e in durum["ekipler"]:
        o = ozet.setdefault(e["tur"], {"ekip": 0, "kapasite": 0, "dolu": 0})
        o["ekip"] += 1
        o["kapasite"] += e["kapasite"]
        o["dolu"] += e["kapasite"] - max(_bos(e), 0)
    return {"ekipler": ozet, "bekleme_listesi": len(durum["bekleme"])}
