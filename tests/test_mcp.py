"""MCP protokol testleri: sunucu bellek içi FastMCP istemcisiyle test edilir (tools/list, tools/call)."""

import json

from fastmcp import Client

from server.triyaj_server import mcp

BEKLENEN = {"adres_cikar", "aciliyet_siniflandir", "tekrar_ihbar_eslestir", "koordinat_dogrula", "adres_netlestir",
            "ihbar_kaydet", "ekip_ata", "kuyruk_ozeti"}


async def test_arac_kesfi():
    async with Client(mcp) as c:
        araclar = await c.list_tools()
    assert {t.name for t in araclar} == BEKLENEN
    for t in araclar:
        assert t.description and t.input_schema["type"] == "object"


async def test_arac_cagrisi_ve_yapilandirilmis_sonuc():
    async with Client(mcp) as c:
        r = await c.call_tool("adres_cikar", {"metin": "Odabaşı Mah. Lale Apt Antakya Hatay"})
    assert not r.is_error
    assert r.structured_content["adres"]["ilce"] == "Antakya"


async def test_gecersiz_girdi_hata_olarak_doner():
    async with Client(mcp) as c:
        bos = await c.call_tool("adres_cikar", {"metin": "   "}, raise_on_error=False)
        yanlis_tip = await c.call_tool("ihbar_kaydet", {"metin": "x", "kuyruk": "YOK", "aciliyet": "ORTA", "gerekce": "-"}, raise_on_error=False)
    assert bos.is_error and "Boş metin" in bos.content[0].text
    assert yanlis_tip.is_error


async def test_is_kurali_dogrulanmamis_adres_acil_kuyruga_giremez():
    async with Client(mcp) as c:
        r = await c.call_tool(
            "ihbar_kaydet",
            {"metin": "ses geliyor", "kuyruk": "ACIL_MUDAHALE", "aciliyet": "KRITIK", "gerekce": "-", "il": "Kahramanmaraş", "ilce": "Antakya"},
            raise_on_error=False,
        )
    assert r.is_error and "doğrulanamadı" in r.content[0].text


async def test_mukerrer_kayit_ana_ihbara_baglanir():
    async with Client(mcp) as c:
        r = await c.call_tool(
            "ihbar_kaydet",
            {"metin": "Lale apt ses var 0533 111 22 33", "kuyruk": "MUKERRER", "aciliyet": "KRITIK", "gerekce": "-", "eslesen_ihbar_id": "IHB-0001"},
        )
        ozet = await c.call_tool("kuyruk_ozeti", {"kuyruk": "MUKERRER"})
    assert r.structured_content["ana_ihbar"]["tekrar_sayisi"] == 1
    son = ozet.structured_content["son_kayitlar"][-1]
    assert "[TELEFON]" in son["ozet"]  # kişisel veri maskelenerek saklandı


# ---- Ekip atama ------------------------------------------------------------------

async def _kaydet(c, **kw):
    girdi = {"metin": "test ihbarı", "gerekce": "-", **kw}
    r = await c.call_tool("ihbar_kaydet", girdi)
    return r.structured_content["ihbar_id"]


async def test_ekip_ata_yerel_ekip_bosken_atar():
    async with Client(mcp) as c:
        ihbar = await _kaydet(c, kuyruk="ACIL_MUDAHALE", aciliyet="KRITIK", kategoriler=["Enkaz Kaldirma"], il="Hatay", ilce="Antakya")
        r = (await c.call_tool("ekip_ata", {"ihbar_id": ihbar})).structured_content
        tekrar = (await c.call_tool("ekip_ata", {"ihbar_id": ihbar})).structured_content
    assert r["atandi"] and r["ekip"]["ekip_id"] == "AK-ANT-1" and not r["bolge_disi_destek"]
    assert tekrar["durum"] == "zaten_atanmis"


async def test_ekip_ata_kapasite_doluysa_karar_vermez_alternatif_listeler():
    async with Client(mcp) as c:
        ihbar = await _kaydet(c, kuyruk="ACIL_MUDAHALE", aciliyet="KRITIK", kategoriler=["Enkaz Kaldirma"],
                              il="Kahramanmaraş", ilce="Onikişubat", mahalle="Şahinkaya")
        dolu = (await c.call_tool("ekip_ata", {"ihbar_id": ihbar})).structured_content
        yanlis = await c.call_tool("ekip_ata", {"ihbar_id": ihbar, "ekip_id": "LOJ-DUL-1"}, raise_on_error=False)
        ata = (await c.call_tool("ekip_ata", {"ihbar_id": ihbar, "ekip_id": dolu["alternatifler"][0]["ekip_id"]})).structured_content
    assert not dolu["atandi"] and dolu["durum"] == "kapasite_dolu"
    assert dolu["yerel_ekipler"][0]["bos_kapasite"] == 0
    alternatifler = dolu["alternatifler"]
    assert alternatifler and alternatifler[0]["ekip_id"] == "AK-TRK-1"  # en yakın boş arama-kurtarma ekibi
    assert [a["mesafe_km"] for a in alternatifler] == sorted(a["mesafe_km"] for a in alternatifler)
    assert yanlis.is_error and "arama_kurtarma" in yanlis.content[0].text
    assert ata["atandi"] and ata["bolge_disi_destek"] and ata["ekip"]["ekip_id"] == "AK-TRK-1"


async def test_ekip_ata_beklemeye_alma_ve_kural_reddi():
    async with Client(mcp) as c:
        ihbar = await _kaydet(c, kuyruk="IHTIYAC", aciliyet="ORTA", kategoriler=["Giysi"], il="Hatay", ilce="Kırıkhan", mahalle="Özyörük")
        dolu = (await c.call_tool("ekip_ata", {"ihbar_id": ihbar})).structured_content
        bekle = (await c.call_tool("ekip_ata", {"ihbar_id": ihbar, "beklemeye_al": True})).structured_content
        dogrulanamadi = await _kaydet(c, kuyruk="DOGRULANAMADI", aciliyet="ORTA")
        red = await c.call_tool("ekip_ata", {"ihbar_id": dogrulanamadi}, raise_on_error=False)
        ozet = (await c.call_tool("kuyruk_ozeti", {})).structured_content
    assert dolu["durum"] == "kapasite_dolu" and dolu["ekip_turu"] == "lojistik"
    assert bekle["durum"] == "beklemede" and bekle["bekleme_sirasi"] == 1
    assert red.is_error and "Yalnızca ACIL_MUDAHALE ve IHTIYAC" in red.content[0].text
    assert ozet["ekip_durumu"]["bekleme_listesi"] == 1


# ---- Kullanıcıya soru (MCP elicitation) ----------------------------------------------

def _yanitlayici(*yanitlar):
    from fastmcp.client.elicitation import ElicitResult

    kalan = list(yanitlar)
    sorular = []

    async def isleyici(mesaj, tip, parametreler, baglam):
        sorular.append((mesaj, parametreler.requested_schema))
        y = kalan.pop(0) if kalan else None
        return ElicitResult(action="accept", content=y) if y else ElicitResult(action="decline")

    return isleyici, sorular


async def test_adres_netlestir_kullaniciya_sorar_ve_yaniti_dogrular():
    isleyici, sorular = _yanitlayici({"il": "Hatay", "ilce": "Defne", "mahalle": "Harbiye"})
    async with Client(mcp, elicitation_handler=isleyici) as c:
        araclar = {t.name: t for t in await c.list_tools()}
        r = (await c.call_tool("adres_netlestir", {"metin": "Çınar apt yanında enkaz, ara 0532 111 22 33"})).structured_content
    assert araclar["adres_netlestir"].meta["kullanici_etkilesimi"] is True
    assert r["durum"] == "tamamlandi" and r["adres"]["ilce"] == "Defne" and r["dogrulama"] == "dogrulandi"
    mesaj, sema = sorular[0]
    assert "0532" not in mesaj and "[TELEFON]" in mesaj  # soruda kişisel veri maskelenir
    assert sema["required"] == ["il", "ilce"]


async def test_adres_netlestir_gecersiz_yanitta_bir_kez_daha_sorar():
    isleyici, sorular = _yanitlayici({"il": "Hatay", "ilce": "Onikişubat"}, {"il": "Hatay", "ilce": "Defne"})
    async with Client(mcp, elicitation_handler=isleyici) as c:
        r = (await c.call_tool("adres_netlestir", {"metin": "enkaz var"})).structured_content
    assert len(sorular) == 2 and "doğrulanamadı" in sorular[1][0]
    assert r["durum"] == "tamamlandi" and r["soru_sayisi"] == 2


async def test_adres_netlestir_kullanici_reddederse_yanit_yok():
    isleyici, _ = _yanitlayici()
    async with Client(mcp, elicitation_handler=isleyici) as c:
        r = (await c.call_tool("adres_netlestir", {"metin": "enkaz var"})).structured_content
    assert r["durum"] == "yanit_yok" and "DOGRULANAMADI" in r["aciklama"]
