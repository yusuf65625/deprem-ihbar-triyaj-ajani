"""Türkçe metin ön işleme: normalizasyon, ASCII katlama ve kişisel veri maskeleme.

Deprem ihbar tweet'leri büyük harf, eksik Türkçe karakter ("isinma", "cadir"),
yapışık kelimeler ve telefon numaraları içerir. Buradaki fonksiyonlar diğer
tüm araçların ortak ön işleme adımıdır.
"""

from __future__ import annotations

import re
import unicodedata

# Türkçe'ye özgü büyük/küçük harf dönüşümü: Python'un lower() fonksiyonu
# "I" harfini "i" yapar, Türkçe'de doğrusu "ı"dır; "İ" ise "i" olmalıdır.
_TR_LOWER = str.maketrans({"I": "ı", "İ": "i"})

# Türkçe karakterleri ASCII karşılıklarına katlar. Tweet'lerde "Kahramanmaras",
# "isinma" gibi yazımlar çok yaygın olduğundan eşleştirme bu biçim üzerinden yapılır.
_ASCII_FOLD = str.maketrans(
    {"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u"}
)


def tr_lower(metin: str) -> str:
    """Türkçe kurallarına uygun küçük harfe çevirir."""
    return metin.translate(_TR_LOWER).lower()


def katla(metin: str) -> str:
    """Küçük harf + ASCII katlama + fazla boşlukları temizleme.

    >>> katla("KAHRAMANMARAŞ Dulkadiroğlu")
    'kahramanmaras dulkadiroglu'
    """
    m = tr_lower(metin)
    m = unicodedata.normalize("NFC", m).translate(_ASCII_FOLD)
    m = re.sub(r"\s+", " ", m)
    return m.strip()


# --- Kişisel veri maskeleme -------------------------------------------------

# Türkiye cep telefonu: +90 5xx xxx xx xx, 0 (5xx) xxx xx xx, 05xxxxxxxxx ...
_TELEFON = re.compile(
    r"(?:\+?\s*90[\s\-]*)?(?:0\s*)?\(?\s*0?\s*5\d{2}\s*\)?[\s\-\.]*\d{3}[\s\-\.]*\d{2}[\s\-\.]*\d{2}(?!\d)"
)
_KULLANICI = re.compile(r"@\w+")
_URL = re.compile(r"https?://\S+")
_MASK = re.compile(r"\[MASK\]")  # Afet Harita veri setindeki isim maskeleri


def kisisel_veri_maskele(metin: str) -> tuple[str, dict[str, int]]:
    """Telefon, kullanıcı adı ve bağlantıları maskeler.

    Döner: (maskelenmiş metin, {"telefon": n, "kullanici": n, "url": n})
    """
    sayac = {"telefon": 0, "kullanici": 0, "url": 0}

    def _say(anahtar: str, etiket: str):
        def _f(_m: re.Match) -> str:
            sayac[anahtar] += 1
            return etiket

        return _f

    m = _URL.sub(_say("url", " "), metin)
    m = _TELEFON.sub(_say("telefon", " [TELEFON] "), m)
    m = _KULLANICI.sub(_say("kullanici", " "), m)
    m = _MASK.sub(" [İSİM] ", m)
    m = re.sub(r"[ \t]+", " ", m).strip()
    return m, sayac


def yapisik_ayir(metin: str) -> str:
    """Tweet'lerde sık görülen yapışık yazımları ayırır.

    "altindalarOdabaşı" -> "altindalar Odabaşı", "no:23Antakya" -> "no:23 Antakya",
    "Mah.Hacı" -> "Mah. Hacı".
    """
    m = re.sub(r"(?<=[a-zçğıöşü])(?=[A-ZÇĞİÖŞÜ][a-zçğıöşü])", " ", metin)
    m = re.sub(r"(?<=\d)(?=[A-Za-zÇĞİÖŞÜçğıöşü]{3,})", " ", m)
    m = re.sub(r"\.(?=[A-Za-zÇĞİÖŞÜçğıöşü]{2,})", ". ", m)
    m = m.replace("/", " / ")
    return re.sub(r"[ \t]+", " ", m)
