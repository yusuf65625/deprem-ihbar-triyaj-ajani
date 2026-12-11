"""Adresin il / ilçe / mahalle tutarlılığını gazetteer ile doğrular ve koordinat verir."""

from __future__ import annotations

import math

from .gazetteer import gazetteer
from .metin import katla

_BOLGE_DISI = {"istanbul", "ankara", "izmir", "bursa", "mersin", "antalya", "konya", "kayseri", "kocaeli"}


def _mesafe_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Haversine uzaklığı (km)."""
    r = 6371.0
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


KARAR_NOTU = {
    "tutarsiz": "Öneriler yalnızca teyit içindir: ihbar metnindeki bilgiyle çeliştikleri için birini adres olarak "
                "kendiniz seçmeyin. Yanlış adrese ekip göndermek pahalıdır; adresi kullanıcıya teyit ettirin "
                "ya da ihbarı DOGRULANAMADI kuyruğuna kaydedin.",
    "belirsiz": "Adaylardan birini kendiniz seçmeyin; metinde ayırt edici bilgi yoksa adresi kullanıcıya "
                "teyit ettirin ya da ihbarı DOGRULANAMADI kuyruğuna kaydedin.",
}


def koordinat_dogrula(
    il: str | None = None,
    ilce: str | None = None,
    mahalle: str | None = None,
    koordinat: list[float] | None = None,
) -> dict:
    sonuc = _koordinat_dogrula(il, ilce, mahalle, koordinat)
    if sonuc.get("durum") in KARAR_NOTU:
        sonuc["karar_notu"] = KARAR_NOTU[sonuc["durum"]]
    return sonuc


def _koordinat_dogrula(
    il: str | None,
    ilce: str | None,
    mahalle: str | None,
    koordinat: list[float] | None,
) -> dict:
    if not any([il, ilce, mahalle, koordinat]):
        raise ValueError("Doğrulama için en az il, ilçe, mahalle veya koordinat verilmelidir.")
    gz = gazetteer()
    uyarilar: list[str] = []
    cikarimlar: list[str] = []
    mahalle_temiz = mahalle
    if mahalle:
        for son in (" mahallesi", " mah.", " mah", " mh.", " mh"):
            if katla(mahalle).endswith(son):
                mahalle_temiz = mahalle[: -len(son)]
                break

    # --- İl ---
    il_n = gz.il_bul(il) if il else None
    if il and not il_n:
        durum = "bolge_disi" if katla(il) in _BOLGE_DISI else "bulunamadi"
        return {
            "durum": durum,
            "girdi": {"il": il, "ilce": ilce, "mahalle": mahalle},
            "aciklama": f"'{il}' deprem bölgesindeki 11 il arasında değil." if durum == "bolge_disi" else f"'{il}' adında bir il bulunamadı.",
            "koordinat": None,
        }

    # --- İlçe ---
    ilce_n = None
    if ilce:
        adaylar = gz.ilce_adaylari(ilce, il_n)
        if not adaylar and il_n:
            baska = gz.ilce_adaylari(ilce)
            if baska:
                return {
                    "durum": "tutarsiz",
                    "girdi": {"il": il, "ilce": ilce, "mahalle": mahalle},
                    "aciklama": f"'{ilce}' ilçesi {il_n} ilinde değil.",
                    "oneriler": [{"il": c.il, "ilce": c.ad} for c in baska],
                    "koordinat": None,
                }
        if len(adaylar) == 1:
            ilce_n = adaylar[0]
            if not il_n:
                il_n = ilce_n.il
                cikarimlar.append(f"il, ilçeden çıkarıldı: {il_n}")
        elif len(adaylar) > 1:
            return {
                "durum": "belirsiz",
                "girdi": {"il": il, "ilce": ilce, "mahalle": mahalle},
                "aciklama": f"'{ilce}' adlı birden fazla ilçe var; il belirtilmeli.",
                "adaylar": [{"il": c.il, "ilce": c.ad} for c in adaylar],
                "koordinat": None,
            }
        else:
            uyarilar.append(f"'{ilce}' ilçesi bulunamadı.")

    # --- Mahalle ---
    mah_n = None
    if mahalle_temiz:
        if ilce_n:
            burada = gz.mahalle_adaylari(mahalle_temiz, ilce_n.il, ilce_n.ad)
            if burada:
                mah_n = burada[0][1]
            else:
                baska = [x for x in gz.mahalle_adaylari(mahalle_temiz, il_n) if x[0] is not ilce_n]
                if baska:
                    return {
                        "durum": "tutarsiz",
                        "girdi": {"il": il, "ilce": ilce, "mahalle": mahalle},
                        "aciklama": f"'{mahalle_temiz}' mahallesi {ilce_n.ad} ilçesinde değil, sözlükte başka ilçede kayıtlı.",
                        "oneriler": [{"il": c.il, "ilce": c.ad, "mahalle": m} for c, m, _ in baska],
                        "koordinat": list(ilce_n.merkez),
                        "koordinat_hassasiyeti": "ilce_merkezi_yaklasik",
                    }
                uyarilar.append(
                    f"'{mahalle_temiz}' mahallesi {ilce_n.ad} için sözlükte yok (sözlük seçilmiş bir alt kümedir); ilçe düzeyinde doğrulandı."
                )
        else:
            adaylar = gz.mahalle_adaylari(mahalle_temiz, il_n)
            ilceler = {(c.il, c.ad): (c, m) for c, m, _ in adaylar}
            if len(ilceler) == 1:
                ilce_n, mah_n = next(iter(ilceler.values()))
                il_n = ilce_n.il
                cikarimlar.append(f"ilçe, mahalleden çıkarıldı: {ilce_n.ad} ({il_n})")
            elif len(ilceler) > 1:
                return {
                    "durum": "belirsiz",
                    "girdi": {"il": il, "ilce": ilce, "mahalle": mahalle},
                    "aciklama": f"'{mahalle_temiz}' adlı mahalle birden fazla ilçede var; ilçe belirlenmeli.",
                    "adaylar": [{"il": k[0], "ilce": k[1], "mahalle": v[1]} for k, v in ilceler.items()],
                    "koordinat": None,
                }
            else:
                baska_il = gz.mahalle_adaylari(mahalle_temiz) if il_n else []
                if baska_il:
                    return {
                        "durum": "tutarsiz",
                        "girdi": {"il": il, "ilce": ilce, "mahalle": mahalle},
                        "aciklama": f"'{mahalle_temiz}' mahallesi {il_n} ilinde bulunamadı; sözlükte başka ilde kayıtlı.",
                        "oneriler": [{"il": c.il, "ilce": c.ad, "mahalle": m} for c, m, _ in baska_il],
                        "koordinat": list(gz.il_merkezi(il_n)),
                        "koordinat_hassasiyeti": "il_merkezi_yaklasik",
                    }
                uyarilar.append(f"'{mahalle_temiz}' mahallesi sözlükte bulunamadı.")

    # --- Sonuç ---
    if ilce_n:
        koord, hassasiyet = list(ilce_n.merkez), "ilce_merkezi_yaklasik"
    elif il_n:
        koord, hassasiyet = list(gz.il_merkezi(il_n)), "il_merkezi_yaklasik"
    else:
        koord, hassasiyet = None, None

    if koordinat and len(koordinat) == 2:
        if koord:
            d = _mesafe_km(tuple(koordinat), tuple(koord))
            if d > 30:
                uyarilar.append(f"Metindeki koordinat ilçe merkezine {d:.0f} km uzak; adresle uyumsuz olabilir.")
            else:
                cikarimlar.append(f"metindeki koordinat ilçe merkezine {d:.1f} km, uyumlu")
        koord, hassasiyet = [float(koordinat[0]), float(koordinat[1])], "metindeki_koordinat"

    if ilce_n and mah_n:
        durum = "dogrulandi"
    elif ilce_n or (koordinat and il_n):
        durum = "kismi"
    elif il_n:
        durum = "kismi"
        uyarilar.append("Yalnızca il düzeyinde doğrulandı; ekip yönlendirmek için yetersiz.")
    else:
        durum = "bulunamadi"

    return {
        "durum": durum,
        "il": il_n,
        "ilce": ilce_n.ad if ilce_n else None,
        "mahalle": mah_n or (mahalle_temiz if ilce_n else None),
        "koordinat": koord,
        "koordinat_hassasiyeti": hassasiyet,
        "afet_bolgesinde": bool(il_n),
        "cikarimlar": cikarimlar,
        "uyarilar": uyarilar,
    }
