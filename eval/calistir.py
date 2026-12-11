"""Test senaryolarını gerçek LLM + MCP sunucusu ile çalıştırır ve sonuç tablosu üretir.

    python -m eval.calistir              # tüm senaryolar
    python -m eval.calistir 2 3 8        # seçili senaryolar

Çıktılar: eval/sonuclar.md (rapora konacak tablo) ve eval/sonuclar.json (tam izler).
Her senaryodan önce ihbar deposu örnek kayıtlara sıfırlanır, böylece sonuçlar tekrarlanabilir.

Kota dostu çalışma: yeni sonuçlar önceki eval/sonuclar.json ile birleştirilir. Kota hatası
(429) ya da geçersiz anahtar (401) olursa kalan senaryolar atlanır ve hangi komutla devam
edileceği yazılır; `python -m eval.calistir 6 7 8 9 10` ile yalnızca kalanlar çalıştırılıp
tablo tamamlanır. Dil modeli hatasıyla biten bir senaryo, önceki geçerli sonucun üzerine
yazılmaz. Temiz başlangıç için: `python -m eval.calistir --yeni`.
Not: Her senaryo dil modeli API'sini çağırır (sağlayıcının kotasından düşer).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK))

from agent.ajan import TriyajAjani  # noqa: E402
from agent.durum import GorevDurumu  # noqa: E402
from agent.llm import LLMHatasi, llm_olustur, model_bilgisi, model_uyarisi  # noqa: E402
from agent.mcp_istemci import MCPIstemci  # noqa: E402
from main import _env_yukle  # noqa: E402
from server.nlp.kayit import depo_sifirla  # noqa: E402


def degerlendir(s: dict, d: GorevDurumu) -> tuple[bool, list[str]]:
    """Senaryonun beklentilerini durumla karşılaştırır. (başarılı mı, notlar)"""
    b = s["beklenen"]
    if d.bitis_nedeni == "llm_hatasi":
        # Diğer notlar bu hatanın sonucudur; asıl nedeni (sunucunun yanıtı dahil) göster.
        return False, [f"LLM hatası: {llm_hata_ozeti(d.nihai_yanit)}"]
    notlar = []
    if d.bitis_nedeni != "tamamlandi":
        notlar.append(f"bitiş nedeni: {d.bitis_nedeni}")
    if b.get("arac_yok") and d.cagrilan_araclar:
        notlar.append("araç çağrılmaması gerekiyordu")
    for a in b.get("zorunlu_araclar", []):
        if a not in d.basarili_araclar:
            notlar.append(f"{a} başarıyla çağrılmadı")
    for a in b.get("yasak_araclar", []):
        if a in d.cagrilan_araclar:
            notlar.append(f"{a} çağrılmamalıydı")
    if "kuyruk" in b:
        kayitlar = [a.sonuc for a in d.adimlar if a.basarili and a.arac == "ihbar_kaydet"]
        kuyruk = kayitlar[-1]["kuyruk"] if kayitlar else None
        if kuyruk != b["kuyruk"]:
            notlar.append(f"kuyruk {kuyruk} (beklenen {b['kuyruk']})")
    if "ekip" in b:
        ekip = ekip_sonucu([{"arac": a.arac, "basarili": a.basarili, "sonuc": a.sonuc} for a in d.adimlar])
        if ekip != b["ekip"]:
            notlar.append(f"ekip {ekip or 'atanmadı'} (beklenen {b['ekip']})")
    if d.hata_sayisi < b.get("en_az_hata", 0):
        notlar.append("beklenen araç hatası oluşmadı")
    return not notlar, notlar


def ekip_sonucu(adimlar: list[dict]) -> str | None:
    """Son başarılı ekip_ata çağrısının sonucu: atandi_yerel | atandi_alternatif | beklemede | kapasite_dolu."""
    son = next((a["sonuc"] for a in reversed(adimlar) if a["arac"] == "ekip_ata" and a["basarili"]), None)
    if not isinstance(son, dict):
        return None
    if son.get("atandi"):
        return "atandi_alternatif" if son.get("bolge_disi_destek") else "atandi_yerel"
    return son.get("durum")


def llm_hata_ozeti(metin: str, azami: int = 320) -> str:
    """'Dil modeline ulaşılamadı: ...' metnini tablo hücresine sığacak hale getirir.

    Açıklamanın yalnızca ilk cümlesi kalır; sunucunun yanıtı (asıl neden) kesilmeden önce gelir.
    """
    metin = metin.removeprefix("Dil modeline ulaşılamadı: ").replace("\n", " ")
    if "Sunucunun yanıtı:" in metin:
        bas, yanit = metin.split("Sunucunun yanıtı:", 1)
        metin = f"{bas.split('. ')[0].rstrip('. ')}. Sunucu: {yanit.strip()}"
    metin = metin.replace("|", "/")
    return metin if len(metin) <= azami else metin[: azami - 1] + "…"


def llm_hatasi_mi(r: dict) -> bool:
    return r["durum"].get("bitis_nedeni") == "llm_hatasi"


def birlestir(eski: list[dict], yeni: list[dict]) -> list[dict]:
    """Önceki sonuçlarla yenileri senaryo numarasına göre birleştirir.

    Yeni sonuç eskisinin yerine geçer; tek istisna: yeni sonuç dil modeli hatasıyla bitmişse
    ve elde LLM hatası olmayan eski bir sonuç varsa eskisi korunur (kota yüzünden iyi sonuç kaybolmasın).
    """
    sonuc = {r["senaryo"]["no"]: r for r in eski}
    for r in yeni:
        onceki = sonuc.get(r["senaryo"]["no"])
        if onceki and llm_hatasi_mi(r) and not llm_hatasi_mi(onceki):
            continue
        sonuc[r["senaryo"]["no"]] = r
    return [sonuc[k] for k in sorted(sonuc)]


async def senaryo_calistir(s: dict, llm) -> dict:
    depo_sifirla()
    eski = {k: os.environ.get(k) for k in s.get("ortam", {})}
    os.environ.update(s.get("ortam", {}))
    yanit = s.get("kullanici_yaniti")

    async def soru_yanitla(mesaj: str, sema: dict) -> dict | None:
        return yanit  # senaryodaki hazır yanıt; yoksa kullanıcı yanıt vermemiş sayılır

    try:
        async with MCPIstemci(soru_yanitlayici=soru_yanitla) as mcp:
            ajan = TriyajAjani(llm, mcp)
            d = await ajan.calistir(s["istek"])
            sorular = list(mcp.sorular)
    finally:
        for k, v in eski.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    basarili, notlar = degerlendir(s, d)
    return {"senaryo": s, "basarili": basarili, "notlar": notlar, "durum": d.ozet(),
            "sorular": sorular, "model": f"{llm.saglayici} / {llm.model}"}


def tablo(sonuclar: list[dict]) -> str:
    satirlar = [
        "| Test | Kategori | Kullanıcı İsteği | Çağrılan Araçlar | Sonuç | Not |",
        "|---|---|---|---|---|---|",
    ]
    for r in sonuclar:
        s, d = r["senaryo"], r["durum"]
        istek = s["istek"].replace("|", "/")
        istek = istek if len(istek) <= 90 else istek[:87] + "…"
        araclar = ", ".join(
            a["arac"] + ("✗" if not a["basarili"] else "") for a in d["adimlar"]
        ) or "—"
        kayit = ""
        for a in d["adimlar"]:
            if a["arac"] == "ihbar_kaydet" and a["basarili"]:
                kayit = f" → {a['sonuc']['kuyruk']}"
            if a["arac"] == "adres_netlestir" and a["basarili"]:
                kayit += " (adres kullanıcıdan)" if a["sonuc"].get("durum") == "tamamlandi" else " (kullanıcı adresi bilmiyor)"
        ekip = ekip_sonucu(d["adimlar"])
        if ekip:
            kayit += {"atandi_yerel": ", yerel ekip", "atandi_alternatif": ", başka ilçeden ekip",
                      "beklemede": ", bekleme listesi", "kapasite_dolu": ", ekip atanamadı"}.get(ekip, "")
        sonuc = "Başarılı" if r["basarili"] else "Başarısız"
        not_ = "; ".join(r["notlar"]) or f"{d['tur_sayisi']} tur{kayit}"
        satirlar.append(f"| {s['no']} | {s['kategori']} | {istek} | {araclar} | {sonuc} | {not_} |")
    basari = sum(r["basarili"] for r in sonuclar)
    satirlar.append("")
    satirlar.append(f"**Toplam: {basari}/{len(sonuclar)} başarılı.** ✗ işaretli çağrılar hata döndüren çağrılardır.")
    return "\n".join(satirlar)


def baslik(sonuclar: list[dict]) -> str:
    modeller = sorted({r["model"] for r in sonuclar if r.get("model")})
    return "# Test Sonuçları\n\nModel: " + ", ".join(f"`{m}`" for m in modeller) + "\n\n"


async def main(secim: list[int], yeni_baslangic: bool = False, cikti: Path | None = None) -> list[dict]:
    _env_yukle()
    cikti = cikti or KOK / "eval"
    senaryolar = json.loads((KOK / "eval" / "senaryolar.json").read_text(encoding="utf-8"))
    if secim:
        senaryolar = [s for s in senaryolar if s["no"] in secim]
    try:
        llm = llm_olustur()
    except LLMHatasi as e:
        print(f"HATA: {e}")
        raise SystemExit(1)
    print(f"LLM: {model_bilgisi(llm)}", flush=True)
    if uyari := model_uyarisi(llm):
        print(f"UYARI: {uyari}", flush=True)
    bekleme = float(os.environ.get("EVAL_BEKLEME", "0"))  # isteğe bağlı ek bekleme (sn)

    yeniler: list[dict] = []
    atlananlar: list[int] = []
    for i, s in enumerate(senaryolar):
        if i and bekleme:
            await asyncio.sleep(bekleme)
        print(f"[{s['no']}] {s['baslik']} ...", flush=True)
        r = await senaryo_calistir(s, llm)
        if llm_hatasi_mi(r):  # asıl nedeni kesmeden göster
            print(f"    BAŞARISIZ  {r['durum']['nihai_yanit']}", flush=True)
        else:
            print(f"    {'BAŞARILI' if r['basarili'] else 'BAŞARISIZ'}  araçlar: {r['durum']['cagrilan_araclar']}  {r['notlar']}", flush=True)
        yeniler.append(r)
        if r["durum"].get("llm_hata_kodu") in (401, 429):
            atlananlar = [x["no"] for x in senaryolar[i + 1:]]
            break

    json_yolu = cikti / "sonuclar.json"
    eskiler = []
    if json_yolu.exists() and not yeni_baslangic:
        try:
            eskiler = json.loads(json_yolu.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            eskiler = []
    sonuclar = birlestir(eskiler, yeniler)
    md = baslik(sonuclar) + tablo(sonuclar) + "\n"
    cikti.mkdir(parents=True, exist_ok=True)
    (cikti / "sonuclar.md").write_text(md, encoding="utf-8")
    json_yolu.write_text(json.dumps(sonuclar, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("\n" + md)
    print(f"Token kullanımı: {llm.toplam_girdi} girdi / {llm.toplam_cikti} çıktı")

    tekrar = sorted({r["senaryo"]["no"] for r in sonuclar if llm_hatasi_mi(r)} | set(atlananlar))
    if atlananlar or tekrar:
        print()
        if atlananlar:
            print("DURDURULDU: dil modeli kota/anahtar hatası verdi (ayrıntı yukarıda); boşuna istek atılmadı.")
            print(f"Atlanan senaryolar: {' '.join(map(str, atlananlar))}")
        print("Kota açılınca (ya da modeli değiştirince) yalnızca bunları çalıştırın; tablo kendiliğinden tamamlanır:")
        print(f"    python -m eval.calistir {' '.join(map(str, tekrar))}")
    return sonuclar


if __name__ == "__main__":
    argumanlar = sys.argv[1:]
    asyncio.run(main([int(x) for x in argumanlar if x.isdigit()], yeni_baslangic="--yeni" in argumanlar))
