"""Tekrar (mükerrer) ihbar eşleştirme ve eksik adres tamamlama.

Aynı enkaz için onlarca farklı tweet atılır; biri tam adres verir, diğeri sadece
"Seçil Apartmanı'ndan ses geliyor" der. Bu modül yeni ihbarı kayıtlı ihbarlarla
iki sinyalle karşılaştırır:
  * Metin benzerliği: karakter n-gram (3-5) TF-IDF + kosinüs. Karakter n-gram,
    Türkçe'nin eklemeli yapısına ("apartmanı/apartmanında/apt") ve yazım
    hatalarına kelime tabanlı modellerden daha dayanıklıdır.
  * Adres benzerliği: çıkarılmış adres alanlarının (mahalle, yol, bina, no)
    bulanık eşleşmesi.
"""

from __future__ import annotations

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .adres import adres_cikar
from .kayit import kayitlari_oku
from .metin import katla

MUKERRER_ESIGI = 0.70


def _adres_benzerligi(a: dict, b: dict) -> tuple[float, list[str]]:
    """İki adres sözlüğünün ortak alanlar üzerinden benzerliği (0-1) ve eşleşen alanlar."""
    agirlik = {"ilce": 0.15, "mahalle": 0.3, "yol": 0.2, "bina": 0.25, "no": 0.1}
    toplam, pay, eslesen = 0.0, 0.0, []
    for alan, w in agirlik.items():
        va, vb = a.get(alan), b.get(alan)
        if not va or not vb:
            continue
        va = " ".join(va) if isinstance(va, list) else str(va)
        vb = " ".join(vb) if isinstance(vb, list) else str(vb)
        skor = fuzz.token_set_ratio(katla(va), katla(vb)) / 100
        toplam += w
        pay += w * skor
        if skor >= 0.8:
            eslesen.append(alan)
    if toplam == 0:
        return 0.0, []
    # Az alan karşılaştırıldıysa güveni düşür
    return pay / toplam * min(1.0, toplam / 0.45), eslesen


def tekrar_ihbar_eslestir(metin: str, il: str | None = None, ilce: str | None = None, en_fazla: int = 3) -> dict:
    kayitlar = kayitlari_oku()
    if il:
        kayitlar = [k for k in kayitlar if not k.get("il") or katla(k["il"]) == katla(il)]
    if ilce:
        kayitlar = [k for k in kayitlar if not k.get("ilce") or katla(k["ilce"]) == katla(ilce)]
    if not kayitlar:
        return {"eslesme_sayisi": 0, "eslesmeler": [], "karsilastirilan_kayit": 0, "adres_tamamlama_onerisi": None}

    yeni = adres_cikar(metin)
    belgeler = [katla(k["metin"]) for k in kayitlar] + [katla(yeni["maskelenmis_metin"])]
    vek = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
    X = vek.fit_transform(belgeler)
    metin_benz = cosine_similarity(X[-1], X[:-1])[0]

    sonuc = []
    for k, mb in zip(kayitlar, metin_benz):
        ab, alanlar = _adres_benzerligi(yeni["adres"], k)
        skor = 0.55 * float(mb) + 0.45 * ab if ab > 0 else 0.8 * float(mb)
        # Aynı mahallede aynı bina: yazım farklı olsa da büyük olasılıkla aynı enkaz
        if {"mahalle", "bina"} <= set(alanlar):
            skor = max(skor, 0.75 + 0.25 * float(mb))
        sonuc.append((skor, float(mb), ab, alanlar, k))
    sonuc.sort(key=lambda x: -x[0])

    eslesmeler = []
    for skor, mb, ab, alanlar, k in sonuc[:en_fazla]:
        if skor < 0.35:
            continue
        eslesmeler.append({
            "ihbar_id": k["id"],
            "skor": round(skor, 3),
            "metin_benzerligi": round(mb, 3),
            "adres_benzerligi": round(ab, 3),
            "eslesen_adres_alanlari": alanlar,
            "iliski": "mukerrer" if skor >= MUKERRER_ESIGI else "olasi_ilgili",
            "kayitli_adres": {a: k.get(a) for a in ("il", "ilce", "mahalle", "yol", "bina", "no")},
            "kuyruk": k.get("kuyruk"),
            "aciliyet": k.get("aciliyet"),
            "metin_ozeti": k["metin"][:140],
        })

    # Yeni ihbarda eksik olup en iyi eşleşmede bulunan alanlar
    oneri = None
    if eslesmeler and eslesmeler[0]["skor"] >= 0.45:
        en_iyi = eslesmeler[0]["kayitli_adres"]
        eksik = {a: v for a, v in en_iyi.items() if v and not yeni["adres"].get(a)}
        if eksik:
            oneri = {"kaynak_ihbar": eslesmeler[0]["ihbar_id"], "tamamlanan_alanlar": eksik}

    return {
        "eslesme_sayisi": len(eslesmeler),
        "eslesmeler": eslesmeler,
        "karsilastirilan_kayit": len(kayitlar),
        "yeni_ihbar_adresi": yeni["adres"],
        "adres_tamamlama_onerisi": oneri,
    }
