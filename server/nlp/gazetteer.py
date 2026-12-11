"""İl / ilçe / mahalle sözlüğü (gazetteer) ve adres doğrulama.

Doğrulama tahmin yürütmez: yalnızca data/gazetteer.json içindeki gerçek
idari birimlerle karşılaştırır. Yazım hataları ("Kahramanmaras", "dulkadiroglu",
"ismetpasa") ASCII katlama + bulanık eşleştirme (RapidFuzz) ile tolere edilir.
"""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

from .metin import katla

VERI_DIZINI = Path(os.environ.get("TRIYAJ_VERI_DIZINI", Path(__file__).resolve().parents[2] / "data"))

# Bulanık eşleştirme eşiği (0-100). 88 üstü: tek harf hatalarını kabul eder,
# farklı yer adlarını (ör. "Kanuni" / "Kanatlı") karıştırmaz.
ESIK = 88


@dataclass
class Ilce:
    il: str
    ad: str
    merkez: tuple[float, float]
    mahalleler: list[str] = field(default_factory=list)


@dataclass
class Gazetteer:
    iller: dict[str, dict]  # katlanmış il adı -> {"ad", "merkez"}
    il_takma: dict[str, str]  # katlanmış takma ad -> il adı
    ilceler: list[Ilce]

    # ---- yardımcı indeksler ----
    def il_bul(self, ad: str | None) -> str | None:
        if not ad:
            return None
        k = katla(ad)
        if k in self.iller:
            return self.iller[k]["ad"]
        if k in self.il_takma:
            return self.il_takma[k]
        aday = process.extractOne(k, list(self.iller), scorer=fuzz.ratio, score_cutoff=ESIK)
        return self.iller[aday[0]]["ad"] if aday else None

    def ilce_adaylari(self, ad: str | None, il: str | None = None) -> list[Ilce]:
        if not ad:
            return []
        k = katla(ad)
        havuz = [i for i in self.ilceler if il is None or i.il == il]
        tam = [i for i in havuz if katla(i.ad) == k]
        if tam:
            return tam
        secim = process.extract(k, [katla(i.ad) for i in havuz], scorer=fuzz.ratio, score_cutoff=ESIK, limit=5)
        return [havuz[idx] for _, _, idx in secim]

    def mahalle_adaylari(self, ad: str | None, il: str | None = None, ilce: str | None = None) -> list[tuple[Ilce, str, float]]:
        """Mahalle adının geçtiği (ilçe, mahalle, skor) listesi."""
        if not ad:
            return []
        k = katla(ad)
        sonuc = []
        for i in self.ilceler:
            if il and i.il != il:
                continue
            if ilce and katla(i.ad) != katla(ilce):
                continue
            for m in i.mahalleler:
                skor = fuzz.ratio(k, katla(m))
                if skor >= ESIK:
                    sonuc.append((i, m, skor))
        sonuc.sort(key=lambda x: -x[2])
        return sonuc

    def il_merkezi(self, il: str) -> tuple[float, float] | None:
        v = self.iller.get(katla(il))
        return tuple(v["merkez"]) if v else None

    # Metin içinde geçen il/ilçe adlarını taramak için kullanılan listeler
    def tum_il_adlari(self) -> dict[str, str]:
        d = {k: v["ad"] for k, v in self.iller.items()}
        d.update(self.il_takma)
        return d


def _yukle_json(yol: Path) -> Gazetteer:
    veri = json.loads(yol.read_text(encoding="utf-8"))
    iller, takma, ilceler = {}, {}, []
    for il in veri["iller"]:
        iller[katla(il["ad"])] = {"ad": il["ad"], "merkez": il["merkez"]}
        for t in il.get("takma_adlar", []):
            takma[katla(t)] = il["ad"]
        for c in il["ilceler"]:
            ilceler.append(Ilce(il=il["ad"], ad=c["ad"], merkez=tuple(c["merkez"]), mahalleler=list(c["mahalleler"])))
    return Gazetteer(iller, takma, ilceler)


def _ek_csv_yukle(gz: Gazetteer, yol: Path) -> None:
    """İsteğe bağlı tam mahalle listesi: data/mahalleler.csv (il,ilce,mahalle)."""
    with yol.open(encoding="utf-8") as f:
        for satir in csv.DictReader(f):
            for c in gz.ilce_adaylari(satir["ilce"], gz.il_bul(satir["il"])):
                ad = satir["mahalle"].strip()
                for son in (" Mahallesi", " Mah.", " Mh."):
                    if ad.endswith(son):
                        ad = ad[: -len(son)]
                if ad and ad not in c.mahalleler:
                    c.mahalleler.append(ad)
                break


@lru_cache(maxsize=1)
def gazetteer() -> Gazetteer:
    gz = _yukle_json(VERI_DIZINI / "gazetteer.json")
    ek = VERI_DIZINI / "mahalleler.csv"
    if ek.exists():
        _ek_csv_yukle(gz, ek)
    return gz
