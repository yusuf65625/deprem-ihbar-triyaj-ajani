"""Kural + sözlük tabanlı Türkçe adres varlık çıkarımı (NER).

Deprem tweet'lerindeki adresler serbest biçimlidir:
    "Hatay/Antakya Odabaşı Mah. Abdi İpekçi Cd. Seçil Apt. No:12 kat 2"
    "ALITASI MAHALLESI 1227.SOKAK MENEKSE APT ADIYAMAN MERKEZ"
Yaklaşım:
  1. Kişisel veriler maskelenir, yapışık yazımlar ayrılır.
  2. Anahtar kelimeler (mahallesi/mah./mh., sokak/sk., caddesi/cd., apt., sitesi, no:)
     bulunur; her birinin solundaki 1-4 kelime, sınır kelimelerine kadar alınır.
  3. İl ve ilçe adları gazetteer ile taranır; belirsiz ilçe adları ("tut", "hani",
     "kale" gibi günlük kelimeler) yalnızca ait oldukları il de metinde geçiyorsa kabul edilir.
  4. Alanlara göre bir tamlık puanı ve eksik alan listesi üretilir. Bu çıktı ajanın
     "adres yeterli mi, eşleştirme denensin mi?" kararının girdisidir.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from .gazetteer import gazetteer
from .metin import katla, kisisel_veri_maskele, tr_lower, yapisik_ayir

# anahtar -> alan adı. Sıra önemli: uzun kalıplar önce.
_ANAHTARLAR = [
    (r"mahallesinde|mahallesinden|mahallesine|mahallesi|mahalle|mah\.?|mh\.?", "mahalle"),
    (r"koyu|koyunde|koyumuz", "koy"),
    (r"sokagi|sokak|sok\.?|sk\.?", "yol"),
    (r"caddesi|cadde|cad\.?|cd\.?", "yol"),
    (r"bulvari|bulvar|bulv\.?|blv\.?", "yol"),
    (r"apartmanindan|apartmaninda|apartmanina|apartmani|apartman|aprtman|apt\.?|ap\.", "bina"),
    (r"sitesinde|sitesinden|sitesi|siteleri|evleri|konutlari|rezidans|plaza|is hani|ishani|blok", "bina"),
]
_ANAHTAR_RE = re.compile(r"(?<![a-z0-9])(" + "|".join(p for p, _ in _ANAHTARLAR) + r")(?![a-z0-9])")
_ALAN = [(re.compile(r"^(?:" + p + r")$"), a) for p, a in _ANAHTARLAR]

_NO_RE = re.compile(r"(?<![a-z])(?:bina no|kapi no|no|numara)\s*[:.]?\s*(\d+(?:[a-z](?![a-z]))?(?:\s*[/\-]\s*\d+)?)")
_KAT_RE = re.compile(r"(?:kat\s*[:.]?\s*(\d+)|(\d+)\s*\.\s*kat(?![a-z]))")
_DAIRE_RE = re.compile(r"(?:daire|d\.)\s*[:.]?\s*(\d+)")
_KOORD_DEC = re.compile(r"(3[5-9]\.\d{3,})\s*[,;\s]\s*(3[5-9]\.\d{3,}|4[0-2]\.\d{3,})")
_KOORD_DMS = re.compile(r"(\d{2})\s*°\s*(\d{1,2})\s*['’]\s*([\d.]+)\s*[\"”]?\s*n\s+(\d{2})\s*°\s*(\d{1,2})\s*['’]\s*([\d.]+)\s*[\"”]?\s*e")

# Bir adres parçasını geriye doğru toplarken durulacak kelimeler
_DUR = {
    "adres", "adresi", "adresimiz", "konum", "lutfen", "acil", "yardim", "ve", "da", "de", "bu",
    "su", "bir", "icin", "olan", "var", "yok", "arkadaslar", "rt", "teyitli", "teyit", "iletisim",
    "hala", "enkaz", "altinda", "ses", "geliyor", "no", "kat", "daire", "[telefon]", "[isim]",
    "mesaj", "gelen", "bilgi", "guncel", "son", "durum", "ihtiyac", "lazim", "adet", "hala",
    "ihtiyacimiz", "bulunan", "olarak", "ile", "veya", "icinde", "karsisi", "yani", "arkasi",
}
# Günlük dilde de geçen ilçe adları: ancak il de geçiyorsa kabul edilir.
_BELIRSIZ_ILCE = {"tut", "hani", "kale", "sur", "maden", "merkez", "kulp", "lice", "egil", "dicle", "feke", "bahce", "baskil", "harran", "kumlu", "belen", "payas", "cinar"}
# Afet bölgesi dışında olup ihbarlarda sık geçen iller (alakasız / bölge dışı tespiti)
_BOLGE_DISI = {
    "istanbul": "İstanbul", "ankara": "Ankara", "izmir": "İzmir", "bursa": "Bursa", "mersin": "Mersin",
    "antalya": "Antalya", "konya": "Konya", "kayseri": "Kayseri", "kocaeli": "Kocaeli", "eskisehir": "Eskişehir",
    "samsun": "Samsun", "trabzon": "Trabzon", "sivas": "Sivas",
}


# Türkçe hal ekleri: "Odabaşında", "Merkezde", "Antakya'dan" -> kök
_EKLER = ("ndan", "nden", "ndaki", "ndeki", "nda", "nde", "dan", "den", "tan", "ten", "daki", "deki", "da", "de", "ta", "te", "ya", "ye", "na", "ne")


def _ek_at(w: str) -> list[str]:
    """Kelimenin olası köklerini döndürür (önce kendisi)."""
    kokler = [w]
    for e in _EKLER:
        if w.endswith(e) and len(w) - len(e) >= 3:
            kokler.append(w[: -len(e)])
    return kokler


def _alan_tipi(anahtar: str) -> str:
    for r, a in _ALAN:
        if r.match(anahtar):
            return a
    return "?"


def _onceki_kelimeler(k: str, bas: int, il_ilce: set[str], azami: int) -> list[tuple[str, int, int]]:
    """k[:bas] metninin sonundaki en fazla `azami` kelimeyi (kelime, başlangıç, bitiş) olarak döndürür.

    Noktalama (virgül, iki nokta, "/", parantez), başka bir adres anahtar kelimesi,
    durma kelimeleri veya il/ilçe adı görülünce durur.
    """
    sinir = max(k.rfind(c, 0, bas) for c in ",:;!?\n|/()")
    parca_bas = sinir + 1
    kelimeler = [(m.group(0), parca_bas + m.start(), parca_bas + m.end()) for m in re.finditer(r"\S+", k[parca_bas:bas])]
    secilen: list[tuple[str, int, int]] = []
    for w, s, e in reversed(kelimeler):
        temiz = w.strip(".'\"’")
        if not temiz or temiz in _DUR or _ANAHTAR_RE.fullmatch(temiz) or _ANAHTAR_RE.fullmatch(w):
            break
        if temiz in il_ilce and secilen:
            break  # "Hatay Antakya Odabaşı mah." -> il/ilçe adı mahalle adına dahil değil
        secilen.append((temiz, s, e))
        if len(secilen) >= azami:
            break
    secilen.reverse()
    return secilen


def _baslik(s: str) -> str:
    """Türkçe uyumlu baş harf büyütme (i -> İ, ı -> I)."""
    buyuk = {"i": "İ", "ı": "I"}
    return " ".join(buyuk.get(w[:1], w[:1].upper()) + w[1:] for w in s.split())


def _orijinal(orijinal: str, k: str, s: int, e: int) -> str:
    """Katlanmış metindeki aralığın orijinal (Türkçe karakterli) karşılığı."""
    parca = orijinal[s:e] if len(orijinal) == len(k) else k[s:e]
    return _baslik(tr_lower(parca.strip(" .,'’")))


def _mahalle_sec(kelimeler: list[tuple[str, int, int]], il: str | None, il_ilce: set[str]):
    """Kelime dizisinin son ekleri içinden gazetteer'de bulunan en uzun mahalleyi seçer.

    Döner: (sözlükteki kanonik ad veya None, metindeki aralık (s, e) veya None)
    """
    gz = gazetteer()
    for n in range(len(kelimeler), 0, -1):
        parca = kelimeler[-n:]
        aday = " ".join(w for w, _, _ in parca)
        bulunan = gz.mahalle_adaylari(aday, il=il) or gz.mahalle_adaylari(aday)
        if bulunan:
            return bulunan[0][1], (parca[0][1], parca[-1][2])
    kalan = [x for x in kelimeler if x[0] not in il_ilce] or kelimeler[-1:]
    kalan = kalan[-2:]
    return None, (kalan[0][1], kalan[-1][2])


def adres_cikar(ham_metin: str) -> dict:
    gz = gazetteer()
    maskeli, sayac = kisisel_veri_maskele(ham_metin)
    ayrik = re.sub(r"\s+", " ", yapisik_ayir(maskeli)).strip()
    k = katla(ayrik)
    kelimeler = re.findall(r"[a-z0-9]+", k)
    il_adlari = gz.tum_il_adlari()
    ilce_adlari = {katla(c.ad) for c in gz.ilceler}
    il_ilce = set(il_adlari) | ilce_adlari

    # --- İl tespiti (tekli ve ikili kelime grupları, hal ekleri atılarak) ---
    bulunan_iller: list[str] = []
    gruplar = [kok for w in kelimeler for kok in _ek_at(w)]
    gruplar += [f"{a}.{b}" for a, b in zip(kelimeler, kelimeler[1:])] + [f"{a}{b}" for a, b in zip(kelimeler, kelimeler[1:])]
    for g in gruplar:
        if g in il_adlari and il_adlari[g] not in bulunan_iller:
            bulunan_iller.append(il_adlari[g])
    if not bulunan_iller:  # yazım hatalı il adları: "kahramaanmaras", "adiyamn"
        for w in kelimeler:
            if len(w) >= 6:
                for anahtar, ad in il_adlari.items():
                    if len(anahtar) >= 5 and fuzz.ratio(w, anahtar) >= 88 and ad not in bulunan_iller:
                        bulunan_iller.append(ad)
    bolge_disi = sorted({ad for w, ad in _BOLGE_DISI.items() if w in kelimeler})

    # --- Anahtar kelimeye dayalı alanlar ---
    il_tahmini = bulunan_iller[0] if len(bulunan_iller) == 1 else None
    mahalle = mahalle_kanonik = None
    yollar: list[str] = []
    binalar: list[str] = []
    kullanilan: set[str] = set()
    for m in _ANAHTAR_RE.finditer(k):
        tip = _alan_tipi(m.group(1))
        azami = 4 if tip == "mahalle" else 3
        onceki = _onceki_kelimeler(k, m.start(), il_ilce, azami)
        if not onceki:
            continue
        if tip == "mahalle" and mahalle is None:
            mahalle_kanonik, (s, e) = _mahalle_sec(onceki, il_tahmini, il_ilce)
            mahalle = mahalle_kanonik or _orijinal(ayrik, k, s, e)
            kullanilan.update(katla(mahalle).split())
        elif tip == "koy" and mahalle is None:
            w, s, e = onceki[-1]
            mahalle = _orijinal(ayrik, k, s, e) + " Köyü"
            kullanilan.add(w)
        elif tip in ("yol", "bina"):
            while len(onceki) > 1 and onceki[0][0] in il_ilce:
                onceki = onceki[1:]
            ad = _orijinal(ayrik, k, onceki[0][1], onceki[-1][2])
            anahtar = m.group(1).rstrip(".")
            if tip == "yol":
                tur = "Sokak" if anahtar.startswith("so") or anahtar == "sk" else ("Bulvarı" if anahtar.startswith("b") else "Caddesi")
                yollar.append(f"{ad} {tur}")
            else:
                tur = "Apartmanı" if anahtar.startswith("ap") else ("Sitesi" if anahtar.startswith("site") else _baslik(anahtar))
                binalar.append(f"{ad} {tur}")
            kullanilan.update(w for w, _, _ in onceki)

    # Anahtar kelimesiz mahalle adı: "Odabaşında ses geliyor", "Alitaşı'nda"
    if mahalle is None:
        for i, w in enumerate(kelimeler):
            if w in kullanilan or w in _DUR:
                continue
            for aday in [" ".join(kelimeler[i : i + 2])] + _ek_at(w):
                if len(aday) < 5:
                    continue
                bulunan = [x for x in (gz.mahalle_adaylari(aday, il=il_tahmini) or gz.mahalle_adaylari(aday)) if x[2] >= 95]
                if bulunan:
                    mahalle = mahalle_kanonik = bulunan[0][1]
                    kullanilan.update(katla(mahalle).split())
                    break
            if mahalle:
                break

    # --- İlçe tespiti ---
    bulunan_ilceler: list[tuple[str, str]] = []  # (il, ilce)
    for w in kelimeler:
        if w in kullanilan:
            continue
        for kok in _ek_at(w):
            adaylar = [c for c in gz.ilceler if katla(c.ad) == kok]
            if not adaylar and len(kok) >= 6:
                adaylar = [c for c in gz.ilceler if fuzz.ratio(kok, katla(c.ad)) >= 92]
            if bulunan_iller:
                ilde = [c for c in adaylar if c.il in bulunan_iller]
                adaylar = ilde or ([] if kok in _BELIRSIZ_ILCE else adaylar)
            elif kok in _BELIRSIZ_ILCE:
                adaylar = []
            if len(adaylar) == 1:
                if (adaylar[0].il, adaylar[0].ad) not in bulunan_ilceler:
                    bulunan_ilceler.append((adaylar[0].il, adaylar[0].ad))
                break

    il = bulunan_iller[0] if bulunan_iller else None
    ilce = None
    if bulunan_ilceler:
        uyumlu = [x for x in bulunan_ilceler if il is None or x[0] == il]
        if uyumlu:
            il, ilce = uyumlu[0]

    # --- Numara / kat / daire / koordinat ---
    no = (m.group(1).replace(" ", "") if (m := _NO_RE.search(k)) else None)
    kat = (next(g for g in m.groups() if g) if (m := _KAT_RE.search(k)) else None)
    daire = (m.group(1) if (m := _DAIRE_RE.search(k)) else None)
    koordinat = None
    if m := _KOORD_DEC.search(k):
        koordinat = [float(m.group(1)), float(m.group(2))]
    elif m := _KOORD_DMS.search(k):
        g = [float(x) for x in m.groups()]
        koordinat = [round(g[0] + g[1] / 60 + g[2] / 3600, 5), round(g[3] + g[4] / 60 + g[5] / 3600, 5)]

    adres = {
        "il": il,
        "ilce": ilce,
        "mahalle": mahalle,
        "mahalle_sozlukte_var": mahalle_kanonik is not None,
        "yol": yollar or None,
        "bina": binalar or None,
        "no": no,
        "kat": kat,
        "daire": daire,
        "koordinat": koordinat,
    }
    # --- Tamlık ---
    puan = (
        (15 if il else 0) + (25 if ilce else 0) + (25 if mahalle else 0)
        + (15 if yollar else 0) + (10 if binalar else 0) + (10 if no else 0)
    )
    if koordinat:
        puan = max(puan, 80)
    eksik = [a for a, v in (("il", il), ("ilce", ilce), ("mahalle", mahalle)) if not v]
    if not (yollar or binalar or no):
        eksik.append("sokak/bina/no")
    # Ekip yönlendirmek için: (ilçe ya da il) + mahalle + (yol | bina | no), ya da koordinat
    yeterli = bool(koordinat) or bool((ilce or il) and mahalle and (yollar or binalar or no))

    durum = "adres_yok" if puan == 0 else ("yeterli" if yeterli else "eksik")
    return {
        "maskelenmis_metin": maskeli,
        "maskelenen_kisisel_veri": sayac,
        "adres": adres,
        "tamlik_puani": puan,
        "durum": durum,
        "eksik_alanlar": eksik,
        "bolge_disi_il": bolge_disi or None,
        "birden_fazla_il": bulunan_iller if len(bulunan_iller) > 1 else None,
    }
