"""İhtiyaç kategorisi ve aciliyet sınıflandırması.

İki katmanlı (hibrit) yapı:
  1. Sözlük + kural katmanı (her zaman çalışır): Türkçe kök/ek varyasyonlarını ASCII
     katlanmış önek eşleştirmesi ile yakalar ("isinamiyorlar", "ısıtıcı" -> Isinma).
  2. İsteğe bağlı istatistiksel model: scripts/model_egit.py ile Afet Harita'nın
     etiketli veri seti üzerinde eğitilen TF-IDF (karakter n-gram) + Lojistik Regresyon.
     data/kategori_modeli.joblib varsa olasılıkları sözlük katmanıyla birleştirilir.

Kategori etiketleri Afet Harita "intent" veri setiyle aynıdır, böylece model ve
değerlendirme betiği bu veri setiyle doğrudan çalışır.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from .gazetteer import VERI_DIZINI
from .metin import katla, kisisel_veri_maskele

KATEGORILER = [
    "Enkaz Kaldirma", "Arama Ekipmani", "Saglik", "Barınma", "Isinma", "Yemek", "Su",
    "Giysi", "Elektrik Kaynagi", "Lojistik", "Alakasiz",
]

# Önek sözlüğü (ASCII katlanmış). "^" ile başlayan desenler kelime başı önekidir;
# boşluk içerenler ifade olarak aranır.
SOZLUK: dict[str, list[str]] = {
    "Enkaz Kaldirma": ["enkaz", "gocuk", "ses gel", "ses var", "sesi gel", "sesler gel", "vinc", "kepce",
                        "is makine", "kurtarma", "hilti", "kiric", "beton kes", "yikil", "binanin altinda",
                        "altinda kal", "ekip yok", "ekip gelmedi", "ekip lazim", "paletli", "madenci", "itfaiye",
                        "akut", "afad ekib"],
    "Arama Ekipmani": ["termal", "dinleme cihaz", "aydinlatma", "projektor", "fener", "arama kopeg", "kamera"],
    "Saglik": ["ilac", "hasta", "yarali", "doktor", "ambulans", "insulin", "diyaliz", "ped ", "bebek bezi",
                "hijyen", "tibbi", "kalp", "seker hasta", "hamile", "dogum", "kanama"],
    "Barınma": ["cadir", "konteyner", "barinma", "barinacak", "sokakta kal", "disarida kal", "kalacak yer"],
    "Isinma": ["isinma", "isinam", "isitici", "soba", "odun", "komur", "yakacak", "soguk", "donmak",
                "donuyor", "battaniye", "isitma", "usuyor", "usuyorlar", "usumek"],
    "Yemek": ["gida", "erzak", "yemek", "ekmek", "mama", "bakliyat", "yiyecek", "konserve", "aclik", "ac kal",
               "ac susuz", "makarna", "kumanya", "sicak corba"],
    "Su": ["su ihtiyac", "su lazim", "su yok", "su ve ", "suyu", "susuz", "icme suyu", "icecek", " su , ", " su . "],
    "Giysi": ["giysi", "kiyafet", "mont", "ayakkabi", "corap", "camasir", "bot ", "kaban", "giyecek", "giyim"],
    "Elektrik Kaynagi": ["jenerator", "elektrik", "kablo", "sarj", "powerbank"],
    "Lojistik": ["mazot", "benzin", "yakit", "arac lazim", "nakliye", "tahliye", "ulasim", "kamyon",
                  "cikabilmek", "cikmak ist"],
}

# Aciliyeti artıran sinyaller
YASAM_BELIRTISI = ["ses gel", "ses var", "sesi gel", "sesler gel", "yasiyor", "canli", "nefes", "duvara vur",
                   "isisi bulun", "termal kamera ile", "hala enkaz", "enkaz altinda", "altindalar", "kurtarilmayi"]
KIRILGAN = ["bebek", "cocuk", "yasli", "hamile", "engelli", "down sendrom", "hasta", "yarali", "aylik"]
ZAMAN = re.compile(r"(\d+)\s*(saattir|saat oldu|saat once|gundur|gun oldu|. saat)")
BILGI_KALIBI = ["haber alamiyoruz", "haber alinamiyor", "ulasamiyoruz", "ulasilamiyor", "kayip", "bilgisi olan",
                "son durum", "dagitim", "teslim edildi", "yardim toplama", "bagis", "is gucu"]

SEVIYELER = ["KRITIK", "YUKSEK", "ORTA", "DUSUK", "ALAKASIZ"]


def _bul(metin: str, desenler: list[str]) -> list[str]:
    return [d.strip() for d in desenler if d in metin]


@lru_cache(maxsize=1)
def _model():
    """Eğitilmiş model varsa yükler (joblib), yoksa None."""
    yol = Path(VERI_DIZINI) / "kategori_modeli.joblib"
    if not yol.exists():
        return None
    try:
        import joblib

        return joblib.load(yol)
    except Exception:  # bozuk / uyumsuz model dosyası: sözlük katmanıyla devam
        return None


def aciliyet_siniflandir(ham_metin: str) -> dict:
    maskeli, _ = kisisel_veri_maskele(ham_metin)
    k = f" {katla(maskeli)} "
    k = re.sub(r"[!?.,;:]+", lambda m: " " + m.group(0)[0] + " ", k)
    k = re.sub(r"\s+", " ", k)

    # 1) Sözlük katmanı
    eslesmeler = {kat: _bul(k, desen) for kat, desen in SOZLUK.items()}
    puanlar = {kat: min(1.0, 0.55 + 0.15 * (len(v) - 1)) if v else 0.0 for kat, v in eslesmeler.items()}
    kaynak = "sozluk"

    # 2) Model katmanı (varsa): olasılıkların ortalaması
    mdl = _model()
    if mdl is not None:
        try:
            olas = mdl["pipeline"].predict_proba([katla(maskeli)])[0]
            for etiket, p in zip(mdl["etiketler"], olas):
                if etiket in puanlar and etiket != "Alakasiz":
                    puanlar[etiket] = round(0.5 * puanlar[etiket] + 0.5 * float(p), 3)
            kaynak = "sozluk+model"
        except Exception:
            pass

    yasam = _bul(k, YASAM_BELIRTISI)
    # Yaşam belirtisi varsa ama hiçbir kategori yakalanmadıysa: arama-kurtarma ihtiyacı
    if yasam and puanlar["Enkaz Kaldirma"] < 0.4:
        puanlar["Enkaz Kaldirma"] = 0.5
        eslesmeler["Enkaz Kaldirma"] = yasam[:1]

    kategoriler = [
        {"kategori": kat, "guven": round(p, 2), "kanit": eslesmeler.get(kat, [])}
        for kat, p in sorted(puanlar.items(), key=lambda x: -x[1])
        if p >= 0.4
    ]

    kirilgan = _bul(k, KIRILGAN)
    bilgi = _bul(k, BILGI_KALIBI)
    zaman = [m.group(0) for m in ZAMAN.finditer(k)]
    kisi = [int(m.group(1)) for m in re.finditer(r"(\d+)\s*(kisi|aile)", k)]
    adlar = {c["kategori"] for c in kategoriler}

    # 3) Aciliyet kuralları (gerekçeleriyle birlikte)
    gerekce: list[str] = []
    skor = 0
    if "Enkaz Kaldirma" in adlar or "Arama Ekipmani" in adlar:
        skor += 50
        gerekce.append("enkaz/arama-kurtarma ihtiyacı")
    if yasam:
        skor += 35
        gerekce.append(f"yaşam belirtisi: {', '.join(yasam[:3])}")
    if "Saglik" in adlar:
        skor += 25
        gerekce.append("sağlık ihtiyacı")
    temel = adlar & {"Barınma", "Isinma", "Yemek", "Su", "Giysi", "Elektrik Kaynagi", "Lojistik"}
    if temel:
        skor += 30 + 5 * (len(temel) - 1)
        gerekce.append(f"temel ihtiyaç: {', '.join(sorted(temel))}")
    if kirilgan:
        skor += 10
        gerekce.append(f"kırılgan grup: {', '.join(kirilgan[:3])}")
    if zaman:
        skor += 5
        gerekce.append(f"süre vurgusu: {zaman[0]}")
    if kisi and max(kisi) >= 5:
        skor += 5
        gerekce.append(f"{max(kisi)} kişi/aile")
    if bilgi and not yasam and not temel:
        skor = min(skor, 25)
        gerekce.append(f"bilgi/kayıp mesajı, açık ihtiyaç yok: {bilgi[0]}")
    skor = min(skor, 100)

    if skor >= 80:
        seviye = "KRITIK"
    elif skor >= 50:
        seviye = "YUKSEK"
    elif skor >= 25:
        seviye = "ORTA"
    elif skor > 0:
        seviye = "DUSUK"
    else:
        seviye = "ALAKASIZ"

    if not kategoriler:
        kategoriler = [{"kategori": "Alakasiz", "guven": 0.6 if not bilgi else 0.5, "kanit": bilgi[:2]}]

    # Belirsizlik: tek zayıf kanıt ya da kategori/aciliyet çelişkisi -> ajan kendi
    # muhakemesiyle karar vermeli veya kullanıcıya bildirmeli.
    toplam_kanit = sum(len(c["kanit"]) for c in kategoriler) + len(yasam) + len(kirilgan)
    belirsiz = (toplam_kanit <= 1 and seviye != "ALAKASIZ") or (bool(bilgi) and bool(yasam))

    return {
        "aciliyet": seviye,
        "aciliyet_skoru": skor,
        "kategoriler": kategoriler,
        "gerekceler": gerekce,
        "belirsiz": belirsiz,
        "yontem": kaynak,
    }
