"""Deprem İhbar Triyaj MCP Sunucusu (FastMCP).

Çalıştırma (stdio):   python -m server.triyaj_server
MCP Inspector ile:     fastmcp dev server/triyaj_server.py

Sunulan araçlar (6):
  adres_cikar            Türkçe adres NER + kişisel veri maskeleme
  aciliyet_siniflandir   ihtiyaç kategorileri + aciliyet seviyesi (gerekçeli)
  tekrar_ihbar_eslestir  kayıtlı ihbarlarla benzerlik, eksik adres tamamlama
  koordinat_dogrula      il/ilçe/mahalle tutarlılığı + koordinat (gazetteer)
  ihbar_kaydet           ihbarı triyaj kuyruğuna kaydeder (iş kuralları sunucuda)
  kuyruk_ozeti           kuyrukların durumu
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

# "python server/triyaj_server.py" ile de çalışabilmesi için proje kökünü ekle
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastmcp import FastMCP  # noqa: E402
from fastmcp.exceptions import ToolError  # noqa: E402

from server.nlp import aciliyet as _aciliyet  # noqa: E402
from server.nlp import adres as _adres  # noqa: E402
from server.nlp import dogrula as _dogrula  # noqa: E402
from server.nlp import eslestir as _eslestir  # noqa: E402
from server.nlp import kayit as _kayit  # noqa: E402
from server.nlp.metin import kisisel_veri_maskele  # noqa: E402

AZAMI_METIN = 2000

mcp = FastMCP(
    name="deprem-triyaj",
    instructions=(
        "Deprem sonrası sosyal medya ihbarlarını (Türkçe) triyaj eden araçlar. "
        "Tipik akış: adres_cikar ve aciliyet_siniflandir ile ihbarı analiz et; adres eksikse "
        "tekrar_ihbar_eslestir ile önceki ihbarlardan tamamla; koordinat_dogrula ile adresi doğrula; "
        "ihbar_kaydet ile uygun kuyruğa kaydet. Her ihbar için tüm araçlar gerekmez."
    ),
)

# --- Hata simülasyonu (demo ve test için) -----------------------------------
# TRIYAJ_HATA_SIMULASYONU="tekrar_ihbar_eslestir,koordinat_dogrula" verilirse
# bu araçların İLK çağrısı geçici bir hata döndürür. Ajanın hatayı ele alıp
# yeniden denediğini göstermek için kullanılır.
_simule = {a.strip() for a in os.environ.get("TRIYAJ_HATA_SIMULASYONU", "").split(",") if a.strip()}
_simule_edildi: set[str] = set()


def _hata_simule(arac: str) -> None:
    if arac in _simule and arac not in _simule_edildi:
        _simule_edildi.add(arac)
        raise ToolError(f"Geçici hata: {arac} servisine şu an ulaşılamıyor (simülasyon). Tekrar deneyebilirsiniz.")


def _metin_kontrol(metin: str) -> str:
    metin = (metin or "").strip()
    if not metin:
        raise ToolError("Boş metin gönderildi. İhbar metnini 'metin' parametresinde verin.")
    if len(metin) > AZAMI_METIN:
        raise ToolError(f"Metin çok uzun ({len(metin)} karakter). En fazla {AZAMI_METIN} karakter kabul edilir.")
    return metin


# --- Araçlar -----------------------------------------------------------------

@mcp.tool
def adres_cikar(
    metin: Annotated[str, Field(description="İhbar metni (tweet). Ham haliyle verin; telefon/kullanıcı adı sunucuda maskelenir.")],
) -> dict:
    """İhbar metninden adres bileşenlerini çıkarır (il, ilçe, mahalle, sokak/cadde, bina, no, kat, koordinat).

    Telefon numaralarını ve kullanıcı adlarını maskeler. Sonuçta 'durum' alanı
    'yeterli' (ekip yönlendirilebilir), 'eksik' veya 'adres_yok' olur ve
    'eksik_alanlar' listesi verilir. 'bolge_disi_il' doluysa ihbar deprem bölgesi
    dışındandır. Adres eksikse tekrar_ihbar_eslestir ile tamamlamayı deneyin.
    """
    _hata_simule("adres_cikar")
    return _adres.adres_cikar(_metin_kontrol(metin))


@mcp.tool
def aciliyet_siniflandir(
    metin: Annotated[str, Field(description="İhbar metni (tweet).")],
) -> dict:
    """İhbarın ihtiyaç kategorilerini ve aciliyet seviyesini belirler.

    Kategoriler: Enkaz Kaldirma, Arama Ekipmani, Saglik, Barınma, Isinma, Yemek, Su,
    Giysi, Elektrik Kaynagi, Lojistik, Alakasiz. Aciliyet: KRITIK (enkaz + yaşam
    belirtisi), YUKSEK, ORTA, DUSUK, ALAKASIZ. 'gerekceler' kararın kanıtlarını,
    'belirsiz': true ise kanıtın zayıf olduğunu gösterir (metni kendin de değerlendir).
    """
    _hata_simule("aciliyet_siniflandir")
    return _aciliyet.aciliyet_siniflandir(_metin_kontrol(metin))


@mcp.tool
def tekrar_ihbar_eslestir(
    metin: Annotated[str, Field(description="Yeni ihbarın metni.")],
    il: Annotated[str | None, Field(description="Biliniyorsa il; aramayı daraltır.")] = None,
    ilce: Annotated[str | None, Field(description="Biliniyorsa ilçe; aramayı daraltır.")] = None,
) -> dict:
    """Yeni ihbarı daha önce kaydedilmiş ihbarlarla karşılaştırır (karakter n-gram TF-IDF + adres benzerliği).

    İki amaçla kullanılır: (1) mükerrer ihbarı tespit etmek ('iliski': 'mukerrer'),
    (2) eksik adresi tamamlamak: 'adres_tamamlama_onerisi' en iyi eşleşmeden
    alınabilecek il/ilçe/sokak/no alanlarını verir. Eşleşme yoksa eslesme_sayisi 0 olur.
    """
    _hata_simule("tekrar_ihbar_eslestir")
    return _eslestir.tekrar_ihbar_eslestir(_metin_kontrol(metin), il=il, ilce=ilce)


@mcp.tool
def koordinat_dogrula(
    il: Annotated[str | None, Field(description="İl adı (ör. Hatay, Kahramanmaraş/Maraş).")] = None,
    ilce: Annotated[str | None, Field(description="İlçe adı (ör. Antakya, Dulkadiroğlu, Merkez).")] = None,
    mahalle: Annotated[str | None, Field(description="Mahalle adı ('Mahallesi' eki olmadan da olur).")] = None,
    koordinat: Annotated[list[float] | None, Field(description="Metinde koordinat varsa [enlem, boylam].")] = None,
) -> dict:
    """Adresin gerçek idari birimlerle tutarlılığını kontrol eder ve koordinat döndürür.

    Durumlar: 'dogrulandi' (il-ilçe-mahalle tutarlı), 'kismi' (ilçe veya yalnız il
    doğrulandı), 'belirsiz' (aynı adlı birden çok ilçe/mahalle; 'adaylar' listesine bak),
    'tutarsiz' (ör. mahalle o ilde yok; 'oneriler' listesine bak), 'bolge_disi', 'bulunamadi'.
    İlçe verilmezse mahalleden çıkarılmaya çalışılır. Tahmin yürütmez, sözlükle kontrol eder.
    """
    _hata_simule("koordinat_dogrula")
    try:
        return _dogrula.koordinat_dogrula(il=il, ilce=ilce, mahalle=mahalle, koordinat=koordinat)
    except ValueError as e:
        raise ToolError(str(e)) from e


KuyrukAdi = Literal["ACIL_MUDAHALE", "IHTIYAC", "DOGRULANAMADI", "MUKERRER", "ALAKASIZ"]
AciliyetAdi = Literal["KRITIK", "YUKSEK", "ORTA", "DUSUK", "ALAKASIZ"]


@mcp.tool
def ihbar_kaydet(
    metin: Annotated[str, Field(description="İhbar metni (sunucuda maskelenerek saklanır).")],
    kuyruk: Annotated[KuyrukAdi, Field(description="Hedef kuyruk.")],
    aciliyet: Annotated[AciliyetAdi, Field(description="Aciliyet seviyesi.")],
    gerekce: Annotated[str, Field(description="Bu kuyruğun neden seçildiğinin kısa açıklaması.")],
    kategoriler: Annotated[list[str] | None, Field(description="İhtiyaç kategorileri.")] = None,
    il: str | None = None,
    ilce: str | None = None,
    mahalle: str | None = None,
    yol: Annotated[list[str] | None, Field(description="Sokak/cadde/bulvar adları.")] = None,
    bina: Annotated[list[str] | None, Field(description="Apartman/site/blok adları.")] = None,
    no: str | None = None,
    koordinat: Annotated[list[float] | None, Field(description="[enlem, boylam]")] = None,
    eslesen_ihbar_id: Annotated[str | None, Field(description="MUKERRER için ana ihbarın kimliği (IHB-xxxx).")] = None,
) -> dict:
    """İhbarı triyaj kuyruğuna kaydeder ve kayıt kimliği döndürür.

    Kuyruklar: ACIL_MUDAHALE (enkaz/yaşam belirtisi/ağır sağlık), IHTIYAC (barınma,
    ısınma, gıda, su, giysi, elektrik, lojistik), DOGRULANAMADI (adres eksik veya
    doğrulanamadı; gönüllü teyit ekibine gider), MUKERRER (eslesen_ihbar_id zorunlu),
    ALAKASIZ. Kural: ACIL_MUDAHALE ve IHTIYAC kuyrukları için il ve ilçe, gazetteer'de
    doğrulanabilir olmalıdır; aksi halde kayıt reddedilir.
    """
    _hata_simule("ihbar_kaydet")
    metin = _metin_kontrol(metin)

    if kuyruk in ("ACIL_MUDAHALE", "IHTIYAC"):
        if not ilce:
            raise ToolError(
                f"{kuyruk} kuyruğu için ilçe zorunludur. Adresi koordinat_dogrula ile doğrulayın "
                "veya ihbarı DOGRULANAMADI kuyruğuna kaydedin."
            )
        kontrol = _dogrula.koordinat_dogrula(il=il, ilce=ilce, mahalle=mahalle)
        if kontrol["durum"] not in ("dogrulandi", "kismi") or not kontrol.get("ilce"):
            raise ToolError(
                f"Adres doğrulanamadı (durum: {kontrol['durum']}). {kontrol.get('aciklama', '')} "
                "Düzeltilmiş adresle tekrar deneyin veya DOGRULANAMADI kuyruğunu kullanın."
            )
        il, ilce = kontrol["il"], kontrol["ilce"]
        mahalle = kontrol.get("mahalle") or mahalle
        koordinat = koordinat or kontrol.get("koordinat")

    ana = None
    if kuyruk == "MUKERRER":
        if not eslesen_ihbar_id:
            raise ToolError("MUKERRER kaydı için eslesen_ihbar_id zorunludur.")
        ana = _kayit.kayit_getir(eslesen_ihbar_id)
        if ana is None:
            raise ToolError(f"{eslesen_ihbar_id} kimlikli bir ihbar bulunamadı.")

    maskeli, _ = kisisel_veri_maskele(metin)
    kayit = _kayit.kayit_ekle({
        "metin": maskeli,
        "il": il, "ilce": ilce, "mahalle": mahalle, "yol": yol, "bina": bina, "no": no,
        "koordinat": koordinat,
        "aciliyet": aciliyet,
        "kategoriler": kategoriler or [],
        "kuyruk": kuyruk,
        "eslesen_ihbar_id": eslesen_ihbar_id,
        "not": gerekce,
    })
    if ana is not None:
        ana_tekrar = _kayit.tekrar_say(eslesen_ihbar_id)
        return {"kaydedildi": True, "ihbar_id": kayit["id"], "kuyruk": kuyruk,
                "ana_ihbar": {"id": ana["id"], "kuyruk": ana["kuyruk"], "aciliyet": ana["aciliyet"], "tekrar_sayisi": ana_tekrar}}
    return {"kaydedildi": True, "ihbar_id": kayit["id"], "kuyruk": kuyruk, "aciliyet": aciliyet,
            "adres": {"il": il, "ilce": ilce, "mahalle": mahalle, "koordinat": koordinat}}


@mcp.tool
def kuyruk_ozeti(
    kuyruk: Annotated[KuyrukAdi | None, Field(description="Yalnızca bu kuyruk; boşsa hepsi.")] = None,
    son: Annotated[int, Field(ge=0, le=20, description="Listelenecek son kayıt sayısı.")] = 5,
) -> dict:
    """Triyaj kuyruklarının özetini verir: kuyruk ve aciliyet bazında sayılar ve son kayıtlar."""
    kayitlar = _kayit.kayitlari_oku()
    sayim: dict[str, int] = {k: 0 for k in _kayit.KUYRUKLAR}
    aciliyet: dict[str, int] = {}
    for k in kayitlar:
        sayim[k["kuyruk"]] = sayim.get(k["kuyruk"], 0) + 1
        aciliyet[k["aciliyet"]] = aciliyet.get(k["aciliyet"], 0) + 1
    secili = [k for k in kayitlar if kuyruk is None or k["kuyruk"] == kuyruk]
    return {
        "toplam": len(kayitlar),
        "kuyruklar": sayim,
        "aciliyet_dagilimi": aciliyet,
        "kuyruk_aciklamalari": _kayit.KUYRUKLAR,
        "son_kayitlar": [
            {a: k.get(a) for a in ("id", "kuyruk", "aciliyet", "il", "ilce", "mahalle")} | {"ozet": k["metin"][:90]}
            for k in secili[-son:]
        ] if son else [],
    }


def main() -> None:
    mcp.run()  # varsayılan taşıma: stdio


if __name__ == "__main__":
    main()
