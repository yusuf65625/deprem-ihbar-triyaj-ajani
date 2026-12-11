"""Deprem İhbar Triyaj Ajanı — terminal arayüzü.

Kullanım:
  python main.py                         # etkileşimli mod
  python main.py --istek "…ihbar…"       # tek istek
  python main.py --senaryo 3             # eval/senaryolar.json içindeki 3. senaryo
  python main.py --sifirla               # ihbar deposunu örnek kayıtlara sıfırla
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from agent.ajan import TriyajAjani
from agent.mcp_istemci import MCPIstemci

KOK = Path(__file__).resolve().parent
konsol = Console()


def _env_yukle() -> None:
    """.env dosyasını (varsa) ortam değişkenlerine yükler; python-dotenv gerektirmez."""
    import os

    yol = KOK / ".env"
    if yol.exists():
        for satir in yol.read_text(encoding="utf-8").splitlines():
            satir = satir.strip()
            if satir and not satir.startswith("#") and "=" in satir:
                k, v = satir.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _kisa(veri, arac: str) -> str:
    """Araç sonucunun sunumda okunabilir kısa özeti."""
    if not isinstance(veri, dict):
        return str(veri)[:300]
    if arac == "adres_cikar":
        a = {k: v for k, v in veri["adres"].items() if v and k != "mahalle_sozlukte_var"}
        return f"durum={veri['durum']} puan={veri['tamlik_puani']} eksik={veri['eksik_alanlar']} adres={json.dumps(a, ensure_ascii=False)}"
    if arac == "aciliyet_siniflandir":
        kat = ", ".join(f"{k['kategori']}({k['guven']})" for k in veri["kategoriler"])
        return f"{veri['aciliyet']} (skor {veri['aciliyet_skoru']}) | {kat}" + (" | BELİRSİZ" if veri["belirsiz"] else "")
    if arac == "tekrar_ihbar_eslestir":
        if not veri["eslesmeler"]:
            return f"eşleşme yok ({veri['karsilastirilan_kayit']} kayıt tarandı)"
        e = veri["eslesmeler"][0]
        s = f"en iyi: {e['ihbar_id']} skor={e['skor']} ({e['iliski']})"
        if veri.get("adres_tamamlama_onerisi"):
            s += f" | tamamlama: {json.dumps(veri['adres_tamamlama_onerisi']['tamamlanan_alanlar'], ensure_ascii=False)}"
        return s
    if arac == "koordinat_dogrula":
        s = f"durum={veri['durum']}"
        for k in ("il", "ilce", "mahalle", "koordinat"):
            if veri.get(k):
                s += f" {k}={veri[k]}"
        for k in ("aciklama", "adaylar", "oneriler", "uyarilar", "cikarimlar"):
            if veri.get(k):
                s += f" | {k}: {json.dumps(veri[k], ensure_ascii=False)[:200]}"
        return s
    if arac == "ihbar_kaydet":
        return json.dumps(veri, ensure_ascii=False)[:300]
    if arac == "kuyruk_ozeti":
        return f"toplam={veri['toplam']} {json.dumps(veri['kuyruklar'], ensure_ascii=False)}"
    return json.dumps(veri, ensure_ascii=False)[:300]


def bildir(tur: str, veri: dict) -> None:
    if tur == "kesif":
        t = Table(title="MCP üzerinden keşfedilen araçlar (tools/list)", show_lines=False)
        t.add_column("Araç", style="cyan")
        t.add_column("Açıklama")
        for ad, aciklama in veri["araclar"]:
            t.add_row(ad, aciklama)
        konsol.print(t)
    elif tur == "plan":
        satirlar = [f"[bold]Tür:[/] {veri['istek_turu']}   [bold]Araç gerekli:[/] {veri['arac_gerekli']}"]
        for i, a in enumerate(veri["adimlar"], 1):
            satirlar.append(f"{i}. [cyan]{a['arac']}[/] — {a['amac']}" + (f" [yellow](koşul: {a['kosul']})[/]" if a["kosul"] else ""))
        satirlar.append(f"[bold]Başarı kriteri:[/] {veri['basari_kriteri']}")
        konsol.print(Panel("\n".join(satirlar), title="📋 Plan", border_style="blue"))
    elif tur == "dusunce":
        konsol.print(f"[dim]💭 (tur {veri['tur']}) {veri['metin'].strip()[:400]}[/]")
    elif tur == "metin":
        konsol.print(f"[white]🗒  {veri['metin'].strip()[:400]}[/]")
    elif tur == "arac_cagrisi":
        konsol.print(f"[bold cyan]🔧 Tur {veri['tur']} → {veri['arac']}[/] {json.dumps(veri['argumanlar'], ensure_ascii=False)[:250]}")
    elif tur == "arac_sonucu":
        if veri["basarili"]:
            konsol.print(f"   [green]✓ {veri['sure_ms']} ms[/] {_kisa(veri['veri'], veri['arac'])}")
        else:
            konsol.print(f"   [red]✗ HATA[/] {veri['hata'][:300]}")
    elif tur == "kontrol":
        konsol.print(f"[yellow]🔁 {veri['mesaj']}[/]")
    elif tur == "uyari":
        konsol.print(f"[yellow]⚠ {veri['mesaj']}[/]")


def _llm():
    from agent.llm import LLMHatasi, llm_olustur, model_bilgisi, model_uyarisi

    try:
        llm = llm_olustur()
    except LLMHatasi as e:
        konsol.print(f"[red]{e}[/]")
        sys.exit(1)
    konsol.print(f"[dim]LLM: {model_bilgisi(llm)}[/]")
    if uyari := model_uyarisi(llm):
        konsol.print(f"[yellow]⚠ {uyari}[/]")
    return llm


async def calistir(istekler: list[str], planlama: bool) -> list:
    llm = _llm()
    sonuclar = []
    async with MCPIstemci() as mcp:
        ajan = TriyajAjani(llm, mcp, bildir=bildir, planlama=planlama)
        await ajan.hazirla()
        for istek in istekler:
            konsol.rule("[bold]Kullanıcı isteği")
            konsol.print(istek)
            durum = await ajan.calistir(istek)
            konsol.print(Panel(durum.nihai_yanit, title="✅ Nihai yanıt" if durum.bitis_nedeni == "tamamlandi" else "⚠ Sonuç",
                               border_style="green" if durum.bitis_nedeni == "tamamlandi" else "red"))
            konsol.print(f"[dim]Turlar: {durum.tur_sayisi} | Araçlar: {' → '.join(durum.cagrilan_araclar) or 'yok'} | "
                         f"Hatalar: {durum.hata_sayisi} | Token: {llm.toplam_girdi} girdi / {llm.toplam_cikti} çıktı[/]")
            sonuclar.append(durum)
    return sonuclar


async def etkilesimli(planlama: bool) -> None:
    llm = _llm()
    async with MCPIstemci() as mcp:
        ajan = TriyajAjani(llm, mcp, bildir=bildir, planlama=planlama)
        await ajan.hazirla()
        konsol.print("[bold]İhbar metnini ya da sorunuzu yazın (çıkmak için: q)[/]")
        while True:
            try:
                istek = konsol.input("[bold magenta]> [/]").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if istek.lower() in {"q", "çık", "cik", "exit"}:
                break
            if not istek:
                continue
            durum = await ajan.calistir(istek)
            konsol.print(Panel(durum.nihai_yanit, title="✅ Nihai yanıt", border_style="green"))
            konsol.print(f"[dim]Araçlar: {' → '.join(durum.cagrilan_araclar) or 'yok'}[/]")


def main() -> None:
    _env_yukle()
    p = argparse.ArgumentParser(description="Deprem ihbar triyaj ajanı (MCP + LLM)")
    p.add_argument("--istek", help="Tek bir istek çalıştır")
    p.add_argument("--senaryo", type=int, help="eval/senaryolar.json içindeki senaryo numarası")
    p.add_argument("--sifirla", action="store_true", help="İhbar deposunu örnek kayıtlara sıfırla")
    p.add_argument("--plansiz", action="store_true", help="Ön planlama adımını kapat (tamamen reaktif ajan)")
    a = p.parse_args()

    if a.sifirla:
        from server.nlp.kayit import depo_sifirla

        depo_sifirla()
        konsol.print("[green]İhbar deposu sıfırlandı (10 örnek kayıt).[/]")
        if not (a.istek or a.senaryo):
            return
    if a.istek:
        asyncio.run(calistir([a.istek], not a.plansiz))
    elif a.senaryo:
        senaryolar = json.loads((KOK / "eval" / "senaryolar.json").read_text(encoding="utf-8"))
        s = next((x for x in senaryolar if x["no"] == a.senaryo), None)
        if s is None:
            sys.exit(f"Senaryo {a.senaryo} bulunamadı.")
        konsol.print(f"[bold]Senaryo {s['no']}: {s['baslik']}[/]")
        asyncio.run(calistir([s["istek"]], not a.plansiz))
    else:
        asyncio.run(etkilesimli(not a.plansiz))


if __name__ == "__main__":
    main()
