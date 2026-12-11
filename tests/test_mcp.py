"""MCP protokol testleri: sunucu bellek içi FastMCP istemcisiyle test edilir (tools/list, tools/call)."""

import json

from fastmcp import Client

from server.triyaj_server import mcp

BEKLENEN = {"adres_cikar", "aciliyet_siniflandir", "tekrar_ihbar_eslestir", "koordinat_dogrula", "ihbar_kaydet", "kuyruk_ozeti"}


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
