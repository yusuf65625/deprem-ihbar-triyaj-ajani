"""NLP araçlarının birim testleri (MCP ve LLM olmadan)."""

import pytest

from server.nlp.aciliyet import aciliyet_siniflandir
from server.nlp.adres import adres_cikar
from server.nlp.dogrula import koordinat_dogrula
from server.nlp.eslestir import tekrar_ihbar_eslestir
from server.nlp.metin import katla, kisisel_veri_maskele


def test_katla_turkce():
    assert katla("KAHRAMANMARAŞ Işık İLÇESİ") == "kahramanmaras isik ilcesi"


@pytest.mark.parametrize("metin", ["0533 433 26 23", "+90 (544) 498 95 57", "05068726758", "0 (535) 040 73 64"])
def test_telefon_maskeleme(metin):
    maskeli, sayac = kisisel_veri_maskele(f"iletişim {metin} lütfen")
    assert sayac["telefon"] == 1 and "[TELEFON]" in maskeli
    assert not any(ch.isdigit() for ch in maskeli)


@pytest.mark.parametrize(
    "metin,il,ilce,mahalle",
    [
        ("Hatay Antakya Odabaşı Mah. Abdi İpekçi Cd. Lale Apt. No:12", "Hatay", "Antakya", "Odabaşı"),
        ("ALITASI MAHALLESI 1227.SOKAK MENEKSE APT ADIYAMAN MERKEZ", "Adıyaman", "Merkez", "Alitaşı"),
        ("İsmetpaşa Mah. Gazeteci Ali Çelik Sokak Konak Apt KAHRAMANMARAŞ/Dulkadiroğlu", "Kahramanmaraş", "Dulkadiroğlu", "İsmetpaşa"),
        ("Kurudere mahallesi Mustafa Taşar caddesi no13 Nurdağı-Gaziantep", "Gaziantep", "Nurdağı", "Kurudere"),
        ("Elmalar Mah(köyü) yeni iskan sok. no 250 Dulkadiroğlu/Maraş", "Kahramanmaraş", "Dulkadiroğlu", "Elmalar"),
        ("siteler mahallesi 2018.sokak Adıyaman Merkezde", "Adıyaman", "Merkez", "Siteler"),
    ],
)
def test_adres_cikar(metin, il, ilce, mahalle):
    a = adres_cikar(metin)["adres"]
    assert (a["il"], a["ilce"], a["mahalle"]) == (il, ilce, mahalle)


def test_adres_eksik_ve_ekli_mahalle():
    r = adres_cikar("Lale apartmanından hala ses geliyor Odabaşında")
    assert r["durum"] == "eksik"
    assert r["adres"]["mahalle"] == "Odabaşı" and r["adres"]["bina"] == ["Lale Apartmanı"]
    assert "ilce" in r["eksik_alanlar"]


def test_adres_yok_ve_bolge_disi():
    assert adres_cikar("lütfen paylaşın çok acil")["durum"] == "adres_yok"
    assert adres_cikar("Oruçreis Mahallesi Esenler İstanbul gönüllü lazım")["bolge_disi_il"] == ["İstanbul"]


def test_koordinat_dms():
    a = adres_cikar("Ekinci Mah. Antakya Koordinat: 36°13’31.9”N 36°09’05.9”E")["adres"]
    assert a["koordinat"] == pytest.approx([36.2255, 36.1516], abs=1e-3)


@pytest.mark.parametrize(
    "metin,seviye,kategori",
    [
        ("enkaz altındalar ses geliyor vinç lazım", "KRITIK", "Enkaz Kaldirma"),
        ("çadır ve ısıtıcı lazım bebek var çok soğuk", "ORTA", "Barınma"),
        ("kronik kalp hastası, ilacı bitti acil", "ORTA", "Saglik"),
        ("yardım toplama noktasına koli taşıyacak gönüllü lazım", "ALAKASIZ", "Alakasiz"),
    ],
)
def test_aciliyet(metin, seviye, kategori):
    r = aciliyet_siniflandir(metin)
    assert r["aciliyet"] == seviye
    assert kategori in [k["kategori"] for k in r["kategoriler"]]


@pytest.mark.parametrize(
    "girdi,durum",
    [
        ({"il": "Hatay", "ilce": "Antakya", "mahalle": "Odabaşı"}, "dogrulandi"),
        ({"mahalle": "Odabaşı"}, "dogrulandi"),
        ({"mahalle": "Cumhuriyet"}, "belirsiz"),
        ({"il": "Kahramanmaraş", "mahalle": "Odabaşı"}, "tutarsiz"),
        ({"il": "Hatay", "ilce": "Dulkadiroğlu"}, "tutarsiz"),
        ({"il": "İstanbul", "ilce": "Esenler"}, "bolge_disi"),
        ({"il": "Malatya", "ilce": "Battalgazi", "mahalle": "Bilinmeyen"}, "kismi"),
        ({"ilce": "Merkez"}, "belirsiz"),
    ],
)
def test_koordinat_dogrula(girdi, durum):
    assert koordinat_dogrula(**girdi)["durum"] == durum


def test_koordinat_dogrula_bos_girdi():
    with pytest.raises(ValueError):
        koordinat_dogrula()


def test_eslestirme_mukerrer_ve_tamamlama():
    r = tekrar_ihbar_eslestir("Lale apartmanından hala ses geliyor Odabaşında")
    e = r["eslesmeler"][0]
    assert e["ihbar_id"] == "IHB-0001" and e["iliski"] == "mukerrer"
    assert r["adres_tamamlama_onerisi"]["tamamlanan_alanlar"]["ilce"] == "Antakya"


def test_eslestirme_yok():
    r = tekrar_ihbar_eslestir("Cumhuriyet mahallesinde çadır lazım")
    assert r["eslesme_sayisi"] == 0 and r["adres_tamamlama_onerisi"] is None


def test_tutarsiz_adreste_oneriler_yalnizca_teyit_icin():
    """Senaryo 5 hatası: ajan 'oneriler'i adres sanmasın diye karar notu eklenir."""
    from server.nlp.dogrula import koordinat_dogrula

    r = koordinat_dogrula(il="Kahramanmaraş", mahalle="Odabaşı")
    assert r["durum"] == "tutarsiz" and r["oneriler"][0]["ilce"] == "Antakya"
    assert "kendiniz seçmeyin" in r["karar_notu"]
    assert "karar_notu" not in koordinat_dogrula(il="Hatay", ilce="Antakya", mahalle="Odabaşı")
