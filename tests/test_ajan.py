"""Ajan döngüsü testleri: gerçek MCP sunucusu (stdio alt süreç) + sahte LLM."""

from agent.ajan import AZAMI_TUR, TriyajAjani
from agent.mcp_istemci import MCPIstemci
from tests.sahte_llm import SahteLLM, arac, metin, son_sonuclar, yanit

PLAN_TRIYAJ = {
    "istek_turu": "ihbar_triyaji", "arac_gerekli": True, "basari_kriteri": "ihbar kuyruğa kaydedildi",
    "adimlar": [
        {"arac": "adres_cikar", "amac": "adres", "kosul": ""},
        {"arac": "tekrar_ihbar_eslestir", "amac": "tamamlama", "kosul": "adres eksikse"},
        {"arac": "ihbar_kaydet", "amac": "kayıt", "kosul": ""},
    ],
}


async def _calistir(llm, istek="test"):
    async with MCPIstemci() as mcp:
        ajan = TriyajAjani(llm, mcp)
        adlar = await ajan.hazirla()
        assert len(adlar) == 8  # araç keşfi MCP üzerinden
        return await ajan.calistir(istek)


async def test_arac_gerektirmeyen_istek():
    llm = SahteLLM(lambda m, n: yanit(metin("Kuyruklar: ACIL_MUDAHALE, IHTIYAC ...")),
                   plan={"istek_turu": "genel_soru", "arac_gerekli": False, "adimlar": [], "basari_kriteri": "-"})
    d = await _calistir(llm)
    assert d.bitis_nedeni == "tamamlandi" and d.cagrilan_araclar == [] and llm.cagri_sayisi == 1


def _dinamik_politika(mesajlar, n):
    """Ara sonuca göre karar: adres eksikse eşleştir, mükerrerse MUKERRER kaydet."""
    s = son_sonuclar(mesajlar)
    if n == 1:
        return yanit(arac("adres_cikar", {"metin": "Lale apartmanından ses geliyor Odabaşında"}),
                     arac("aciliyet_siniflandir", {"metin": "Lale apartmanından ses geliyor Odabaşında"}))
    if "adres_cikar" in s:
        if s["adres_cikar"]["veri"]["durum"] != "yeterli":
            return yanit(arac("tekrar_ihbar_eslestir", {"metin": "Lale apartmanından ses geliyor Odabaşında"}))
        return yanit(metin("adres yeterli"))
    if "tekrar_ihbar_eslestir" in s:
        e = s["tekrar_ihbar_eslestir"]["veri"]["eslesmeler"]
        if e and e[0]["iliski"] == "mukerrer":
            return yanit(arac("ihbar_kaydet", {"metin": "Lale apartmanından ses geliyor", "kuyruk": "MUKERRER",
                                               "aciliyet": "KRITIK", "gerekce": "mükerrer", "eslesen_ihbar_id": e[0]["ihbar_id"]}))
        return yanit(arac("ihbar_kaydet", {"metin": "x", "kuyruk": "DOGRULANAMADI", "aciliyet": "KRITIK", "gerekce": "eşleşme yok"}))
    return yanit(metin("Mükerrer ihbar IHB-0001'e bağlandı."))


async def test_eksik_adres_dinamik_karar_mukerrer():
    d = await _calistir(SahteLLM(_dinamik_politika, plan=PLAN_TRIYAJ))
    assert d.cagrilan_araclar == ["adres_cikar", "aciliyet_siniflandir", "tekrar_ihbar_eslestir", "ihbar_kaydet"]
    assert d.bitis_nedeni == "tamamlandi"
    kayit = d.bulgular["ihbar_kaydet"]
    assert kayit["kuyruk"] == "MUKERRER" and kayit["ana_ihbar"]["id"] == "IHB-0001"


async def test_gecici_hata_sonrasi_yeniden_deneme(monkeypatch):
    monkeypatch.setenv("TRIYAJ_HATA_SIMULASYONU", "koordinat_dogrula")

    def politika(mesajlar, n):
        s = son_sonuclar(mesajlar)
        if n == 1 or ("koordinat_dogrula" in s and s["koordinat_dogrula"]["hata"]):
            return yanit(arac("koordinat_dogrula", {"il": "Malatya", "ilce": "Battalgazi", "mahalle": "Karabağlar"}))
        return yanit(metin("doğrulandı"))

    d = await _calistir(SahteLLM(politika))
    assert d.cagrilan_araclar == ["koordinat_dogrula", "koordinat_dogrula"]
    assert d.hata_sayisi == 1 and d.adimlar[1].basarili
    assert d.bulgular["koordinat_dogrula"]["durum"] == "dogrulandi"


async def test_is_kurali_reddi_alternatif_yol():
    """Doğrulanmamış adresle ACIL kaydı reddedilir; ajan DOGRULANAMADI kuyruğuna geçer."""
    def politika(mesajlar, n):
        s = son_sonuclar(mesajlar)
        if n == 1:
            return yanit(arac("ihbar_kaydet", {"metin": "ses var", "kuyruk": "ACIL_MUDAHALE", "aciliyet": "KRITIK", "gerekce": "-"}))
        if s.get("ihbar_kaydet", {}).get("hata"):
            assert "DOGRULANAMADI" in s["ihbar_kaydet"]["veri"]
            return yanit(arac("ihbar_kaydet", {"metin": "ses var", "kuyruk": "DOGRULANAMADI", "aciliyet": "KRITIK", "gerekce": "adres yok"}))
        return yanit(metin("teyit ekibine iletildi"))

    d = await _calistir(SahteLLM(politika))
    assert [a.basarili for a in d.adimlar] == [False, True]
    assert d.bulgular["ihbar_kaydet"]["kuyruk"] == "DOGRULANAMADI"


async def test_tamamlanma_kontrolu_eksik_adimi_yakalar():
    """Model kaydı unutup bitirmeye çalışırsa ajan bir kez 'görev tamam mı?' diye sorar."""
    def politika(mesajlar, n):
        son = mesajlar[-1]["content"]
        if n == 1:
            return yanit(arac("adres_cikar", {"metin": "Odabaşı Mah. Lale Apt No 12 Antakya Hatay"}))
        if isinstance(son, str) and son.startswith("[Tamamlanma kontrolü]"):
            assert "ihbar_kaydet" in son
            return yanit(arac("ihbar_kaydet", {"metin": "Lale apt", "kuyruk": "MUKERRER", "aciliyet": "KRITIK",
                                               "gerekce": "-", "eslesen_ihbar_id": "IHB-0001"}))
        return yanit(metin("bitti"))

    d = await _calistir(SahteLLM(politika, plan=PLAN_TRIYAJ))
    assert d.kontrol_yapildi and "ihbar_kaydet" in d.basarili_araclar and d.bitis_nedeni == "tamamlandi"


async def test_bilinmeyen_arac_ve_ardisik_hata_notu():
    gorulen = []

    def politika(mesajlar, n):
        s = son_sonuclar(mesajlar)
        if "olmayan_arac" in s:
            gorulen.append(s["olmayan_arac"]["veri"])
        if n <= 2:
            return yanit(arac("olmayan_arac", {}))
        return yanit(metin("bu araç yok"))

    d = await _calistir(SahteLLM(politika))
    assert d.hata_sayisi == 2 and "Ajan notu" in gorulen[-1]


async def test_azami_tur_siniri():
    d = await _calistir(SahteLLM(lambda m, n: yanit(arac("kuyruk_ozeti", {"son": 0}))))
    assert d.bitis_nedeni == "azami_tur" and d.tur_sayisi == AZAMI_TUR


# ---- Yeniden planlama: ekip kapasitesi ve kullanıcıya soru ------------------------------

def _ekip_politikasi(aciliyet: str, il: str, ilce: str, kategori: str, kuyruk: str):
    """Ekip doluysa aciliyete göre karar: KRITIK/YUKSEK -> en yakın alternatif, değilse beklemeye al."""
    def politika(mesajlar, n):
        s = son_sonuclar(mesajlar)
        if n == 1:
            return yanit(arac("ihbar_kaydet", {"metin": "ihbar", "kuyruk": kuyruk, "aciliyet": aciliyet, "gerekce": "-",
                                               "kategoriler": [kategori], "il": il, "ilce": ilce}))
        if "ihbar_kaydet" in s:
            return yanit(arac("ekip_ata", {"ihbar_id": s["ihbar_kaydet"]["veri"]["ihbar_id"]}))
        if "ekip_ata" in s:
            v = s["ekip_ata"]["veri"]
            if v["durum"] == "kapasite_dolu":
                if aciliyet in ("KRITIK", "YUKSEK"):
                    return yanit(arac("ekip_ata", {"ihbar_id": v["ihbar"]["ihbar_id"], "ekip_id": v["alternatifler"][0]["ekip_id"]}))
                return yanit(arac("ekip_ata", {"ihbar_id": v["ihbar"]["ihbar_id"], "beklemeye_al": True}))
        return yanit(metin("tamam"))
    return politika


async def test_ekip_dolu_kritik_ihbar_baska_ilceden_ekip():
    d = await _calistir(SahteLLM(_ekip_politikasi("KRITIK", "Kahramanmaraş", "Onikişubat", "Enkaz Kaldirma", "ACIL_MUDAHALE")))
    assert d.cagrilan_araclar == ["ihbar_kaydet", "ekip_ata", "ekip_ata"]
    assert d.adimlar[1].sonuc["durum"] == "kapasite_dolu"  # ara sonuç
    son = d.adimlar[2].sonuc
    assert son["atandi"] and son["bolge_disi_destek"] and son["ekip"]["ekip_id"] == "AK-TRK-1"


async def test_ekip_dolu_kritik_olmayan_ihtiyac_beklemeye_alinir():
    d = await _calistir(SahteLLM(_ekip_politikasi("ORTA", "Hatay", "Kırıkhan", "Giysi", "IHTIYAC")))
    assert d.cagrilan_araclar == ["ihbar_kaydet", "ekip_ata", "ekip_ata"]
    assert d.adimlar[2].sonuc["durum"] == "beklemede"


def _soru_politikasi(mesajlar, n):
    """Adres yoksa kullanıcıya sor; yanıt gelirse o adresle kaydet, gelmezse DOGRULANAMADI."""
    s = son_sonuclar(mesajlar)
    if n == 1:
        return yanit(arac("adres_cikar", {"metin": "Çınar apartmanının yanında enkaz var, ses geliyor"}))
    if "adres_cikar" in s:
        return yanit(arac("adres_netlestir", {"metin": "Çınar apartmanının yanında enkaz var", "eksik_alanlar": ["il", "ilce"]}))
    if "adres_netlestir" in s:
        v = s["adres_netlestir"]["veri"]
        if v["durum"] == "tamamlandi":
            a = v["adres"]
            return yanit(arac("ihbar_kaydet", {"metin": "enkaz", "kuyruk": "ACIL_MUDAHALE", "aciliyet": "KRITIK",
                                               "kategoriler": ["Enkaz Kaldirma"], "gerekce": "adres kullanıcıdan",
                                               "il": a["il"], "ilce": a["ilce"], "mahalle": a["mahalle"]}))
        return yanit(arac("ihbar_kaydet", {"metin": "enkaz", "kuyruk": "DOGRULANAMADI", "aciliyet": "KRITIK", "gerekce": "adres yok"}))
    return yanit(metin("bitti"))


async def _soru_ile_calistir(yanit_sozlugu):
    sorular = []

    async def yanitla(mesaj, sema):
        sorular.append(mesaj)
        return yanit_sozlugu

    async with MCPIstemci(soru_yanitlayici=yanitla) as mcp:
        ajan = TriyajAjani(SahteLLM(_soru_politikasi), mcp)
        await ajan.hazirla()
        return await ajan.calistir("Triyaj et"), sorular


async def test_adres_cozulemezse_kullaniciya_sorar_ve_yanitla_devam_eder():
    d, sorular = await _soru_ile_calistir({"il": "Hatay", "ilce": "Defne", "mahalle": "Harbiye"})
    assert len(sorular) == 1 and "adresi çözülemedi" in sorular[0]
    assert d.cagrilan_araclar == ["adres_cikar", "adres_netlestir", "ihbar_kaydet"]
    assert d.bulgular["ihbar_kaydet"]["kuyruk"] == "ACIL_MUDAHALE"
    assert d.bulgular["ihbar_kaydet"]["adres"]["ilce"] == "Defne"


async def test_kullanici_yanit_vermezse_dogrulanamadi():
    d, sorular = await _soru_ile_calistir(None)
    assert len(sorular) == 1
    assert d.bulgular["adres_netlestir"]["durum"] == "yanit_yok"
    assert d.bulgular["ihbar_kaydet"]["kuyruk"] == "DOGRULANAMADI"


# ---- Geçersiz kullanıcı isteği ------------------------------------------------------------

async def test_bos_ihbar_hatasi_modele_doner_ve_kayit_yapilmaz():
    """'Şu ihbarı triyaj et:' (metin yok): sunucunun 'Boş metin' hatası is_error ile modele ulaşır,
    ajan kayıt açmadan kullanıcıdan metni ister ve görevi düzgün bitirir."""
    gorulen = {}

    def politika(mesajlar, n):
        s = son_sonuclar(mesajlar)
        if n == 1:
            return yanit(arac("adres_cikar", {"metin": "   "}))
        if "adres_cikar" in s:
            gorulen.update(s["adres_cikar"])
            return yanit(metin("İhbar metni boş geldi. Lütfen triyaj edilecek ihbarın metnini yazın."))
        # Döngü metin yanıtından sonra durmazsa buraya düşer; kayıt açılır ve aşağıdaki assert yakalar.
        return yanit(arac("ihbar_kaydet", {"metin": "-", "kuyruk": "DOGRULANAMADI", "aciliyet": "DUSUK", "gerekce": "-"}))

    d = await _calistir(SahteLLM(politika), istek="Şu ihbarı triyaj et:")
    assert gorulen["hata"] and "Boş metin" in gorulen["veri"]  # hata modele is_error ile ulaştı
    assert d.cagrilan_araclar == ["adres_cikar"] and d.hata_sayisi == 1
    assert "ihbar_kaydet" not in d.bulgular and d.kayit_kimlikleri() == []
    assert d.bitis_nedeni == "tamamlandi" and "metnini yazın" in d.nihai_yanit
