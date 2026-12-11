"""Afet Harita (deprem-ml) ekibinin Hugging Face'te paylaştığı etiketli ihbar verisini indirir.

    pip install datasets
    python scripts/veri_indir.py

Kaynak: deprem-private/intent_train_v13_anonymized ve intent_test_v13_anonymized
(2023 Kahramanmaraş depremleri sonrası tweet'ler; isimler [MASK] ile anonimleştirilmiş,
çok etiketli ihtiyaç sınıfları). Not: veri setinde metin sütununun adı "image_url"dir.

Veri setinde telefon numaraları hâlâ bulunduğu için kaydetmeden önce maskelenir.
Çıktı: data/hf_intent_train.jsonl, data/hf_intent_test.jsonl  ({"metin", "kategoriler"})
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.nlp.metin import kisisel_veri_maskele  # noqa: E402

VERI = Path(__file__).resolve().parents[1] / "data"
SETLER = {
    "train": "deprem-private/intent_train_v13_anonymized",
    "test": "deprem-private/intent_test_v13_anonymized",
}


def main() -> None:
    try:
        from datasets import load_dataset
    except ImportError:
        sys.exit("Önce: pip install datasets")
    for ad, kimlik in SETLER.items():
        ds = load_dataset(kimlik, split="train")
        metin_sutunu = "text" if "text" in ds.column_names else "image_url"
        yol = VERI / f"hf_intent_{ad}.jsonl"
        n = 0
        with yol.open("w", encoding="utf-8") as f:
            for satir in ds:
                metin = (satir[metin_sutunu] or "").strip()
                if not metin or not satir["label"]:
                    continue
                maskeli, _ = kisisel_veri_maskele(metin)
                f.write(json.dumps({"metin": maskeli, "kategoriler": list(satir["label"])}, ensure_ascii=False) + "\n")
                n += 1
        print(f"{kimlik} -> {yol.name}: {n} örnek")


if __name__ == "__main__":
    main()
