"""MCP araçlarının NLP başarımını etiketli veri üzerinde ölçer (LLM gerektirmez).

    python scripts/arac_degerlendir.py                         # data/ornek_ihbarlar.jsonl
    python scripts/arac_degerlendir.py data/hf_intent_test.jsonl   # Afet Harita test seti (veri_indir.py ile)

Ölçülenler:
  * Kategori sınıflandırma: örnek bazlı ve etiket bazlı precision / recall / F1 (çok etiketli)
  * Adres çıkarımı: il / ilçe / mahalle doğruluğu (yalnızca adres etiketi olan satırlarda)
  * Aciliyet: beklenen seviyeyle tam eşleşme oranı (etiket varsa)
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.nlp.aciliyet import KATEGORILER, aciliyet_siniflandir  # noqa: E402
from server.nlp.adres import adres_cikar  # noqa: E402


def main(yol: str) -> None:
    satirlar = [json.loads(s) for s in Path(yol).read_text(encoding="utf-8").splitlines() if s.strip()]
    tp, fp, fn = Counter(), Counter(), Counter()
    tam_eslesme = 0
    adres_dogru, adres_toplam = Counter(), 0
    aciliyet_dogru = aciliyet_toplam = 0

    for s in satirlar:
        r = aciliyet_siniflandir(s["metin"])
        tahmin = {k["kategori"] for k in r["kategoriler"]}
        gercek = set(s["kategoriler"])
        for e in KATEGORILER:
            if e in tahmin and e in gercek:
                tp[e] += 1
            elif e in tahmin:
                fp[e] += 1
            elif e in gercek:
                fn[e] += 1
        tam_eslesme += tahmin == gercek
        if s.get("aciliyet"):
            aciliyet_toplam += 1
            aciliyet_dogru += r["aciliyet"] == s["aciliyet"]
        if "il" in s and s.get("il"):
            adres_toplam += 1
            a = adres_cikar(s["metin"])["adres"]
            for alan in ("il", "ilce", "mahalle"):
                adres_dogru[alan] += (a[alan] or "").lower() == (s[alan] or "").lower()

    print(f"\nVeri: {yol}  ({len(satirlar)} örnek)\n")
    print(f"{'Kategori':<18}{'P':>7}{'R':>7}{'F1':>7}{'destek':>8}")
    toplam_tp = toplam_fp = toplam_fn = 0
    for e in KATEGORILER:
        p = tp[e] / (tp[e] + fp[e]) if tp[e] + fp[e] else 0.0
        r_ = tp[e] / (tp[e] + fn[e]) if tp[e] + fn[e] else 0.0
        f1 = 2 * p * r_ / (p + r_) if p + r_ else 0.0
        destek = tp[e] + fn[e]
        if destek or fp[e]:
            print(f"{e:<18}{p:>7.2f}{r_:>7.2f}{f1:>7.2f}{destek:>8}")
        toplam_tp, toplam_fp, toplam_fn = toplam_tp + tp[e], toplam_fp + fp[e], toplam_fn + fn[e]
    mp = toplam_tp / (toplam_tp + toplam_fp) if toplam_tp + toplam_fp else 0
    mr = toplam_tp / (toplam_tp + toplam_fn) if toplam_tp + toplam_fn else 0
    print(f"{'MİKRO ORTALAMA':<18}{mp:>7.2f}{mr:>7.2f}{(2 * mp * mr / (mp + mr) if mp + mr else 0):>7.2f}")
    print(f"\nTam etiket kümesi eşleşmesi: {tam_eslesme / len(satirlar):.2%}")
    if aciliyet_toplam:
        print(f"Aciliyet seviyesi doğruluğu: {aciliyet_dogru / aciliyet_toplam:.2%} ({aciliyet_toplam} örnek)")
    if adres_toplam:
        print("Adres çıkarımı doğruluğu: " + ", ".join(f"{a}={adres_dogru[a] / adres_toplam:.2%}" for a in ("il", "ilce", "mahalle")) + f" ({adres_toplam} örnek)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1] / "data" / "ornek_ihbarlar.jsonl"))
