"""Test senaryolarını gerçek LLM + MCP sunucusu ile çalıştırır ve sonuç tablosu üretir.

    python -m eval.calistir              # tüm senaryolar
    python -m eval.calistir 2 3 8        # seçili senaryolar

Çıktılar: eval/sonuclar.md (rapora konacak tablo) ve eval/sonuclar.json (tam izler).
Her senaryodan önce ihbar deposu örnek kayıtlara sıfırlanır, böylece sonuçlar tekrarlanabilir.
Not: Her senaryo dil modeli API'sini çağırır (ücretlidir).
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
from agent.llm import llm_olustur  # noqa: E402
from agent.mcp_istemci import MCPIstemci  # noqa: E402
from main import _env_yukle  # noqa: E402
from server.nlp.kayit import depo_sifirla  # noqa: E402


def degerlendir(s: dict, d: GorevDurumu) -> tuple[bool, list[str]]:
    """Senaryonun beklentilerini durumla karşılaştırır. (başarılı mı, notlar)"""
    b = s["beklenen"]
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
    if d.hata_sayisi < b.get("en_az_hata", 0):
        notlar.append("beklenen araç hatası oluşmadı")
    return not notlar, notlar


async def senaryo_calistir(s: dict, llm) -> dict:
    depo_sifirla()
    eski = {k: os.environ.get(k) for k in s.get("ortam", {})}
    os.environ.update(s.get("ortam", {}))
    try:
        async with MCPIstemci() as mcp:
            ajan = TriyajAjani(llm, mcp)
            d = await ajan.calistir(s["istek"])
    finally:
        for k, v in eski.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    basarili, notlar = degerlendir(s, d)
    return {"senaryo": s, "basarili": basarili, "notlar": notlar, "durum": d.ozet()}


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
        sonuc = "Başarılı" if r["basarili"] else "Başarısız"
        not_ = "; ".join(r["notlar"]) or f"{d['tur_sayisi']} tur{kayit}"
        satirlar.append(f"| {s['no']} | {s['kategori']} | {istek} | {araclar} | {sonuc} | {not_} |")
    basari = sum(r["basarili"] for r in sonuclar)
    satirlar.append("")
    satirlar.append(f"**Toplam: {basari}/{len(sonuclar)} başarılı.** ✗ işaretli çağrılar hata döndüren çağrılardır.")
    return "\n".join(satirlar)


async def main(secim: list[int]) -> None:
    _env_yukle()
    senaryolar = json.loads((KOK / "eval" / "senaryolar.json").read_text(encoding="utf-8"))
    if secim:
        senaryolar = [s for s in senaryolar if s["no"] in secim]
    llm = llm_olustur()
    bekleme = float(os.environ.get("EVAL_BEKLEME", "0"))  # ücretsiz katmanda dakikalık sınır için
    sonuclar = []
    for i, s in enumerate(senaryolar):
        if i and bekleme:
            await asyncio.sleep(bekleme)
        print(f"[{s['no']}] {s['baslik']} ...", flush=True)
        r = await senaryo_calistir(s, llm)
        print(f"    {'BAŞARILI' if r['basarili'] else 'BAŞARISIZ'}  araçlar: {r['durum']['cagrilan_araclar']}  {r['notlar']}")
        sonuclar.append(r)
    md = f"# Test Sonuçları\n\nModel: `{llm.saglayici} / {llm.model}`\n\n" + tablo(sonuclar) + "\n"
    (KOK / "eval" / "sonuclar.md").write_text(md, encoding="utf-8")
    (KOK / "eval" / "sonuclar.json").write_text(json.dumps(sonuclar, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("\n" + md)
    print(f"Token kullanımı: {llm.toplam_girdi} girdi / {llm.toplam_cikti} çıktı")


if __name__ == "__main__":
    asyncio.run(main([int(x) for x in sys.argv[1:]]))
