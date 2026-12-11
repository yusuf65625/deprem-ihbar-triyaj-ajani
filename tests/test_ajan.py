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
        assert len(adlar) == 6  # araç keşfi MCP üzerinden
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
