"""İhtiyaç kategorisi için istatistiksel model eğitir (TF-IDF karakter n-gram + Lojistik Regresyon).

    python scripts/veri_indir.py      # önce veriyi indir
    python scripts/model_egit.py      # data/kategori_modeli.joblib üretir

Model dosyası varsa aciliyet_siniflandir aracı sözlük katmanıyla birlikte bu modeli de
kullanır (hibrit). Karakter n-gram, Türkçe'nin eklemeli yapısı ve tweet'lerdeki yazım
hataları için kelime tabanlı temsile göre daha dayanıklıdır.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, f1_score
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import MultiLabelBinarizer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.nlp.metin import katla, kisisel_veri_maskele  # noqa: E402

VERI = Path(__file__).resolve().parents[1] / "data"


def oku(yol: Path) -> tuple[list[str], list[list[str]]]:
    satirlar = [json.loads(s) for s in yol.read_text(encoding="utf-8").splitlines() if s.strip()]
    return [katla(kisisel_veri_maskele(s["metin"])[0]) for s in satirlar], [s["kategoriler"] for s in satirlar]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--egitim", default=str(VERI / "hf_intent_train.jsonl"))
    p.add_argument("--test", default=str(VERI / "hf_intent_test.jsonl"))
    p.add_argument("--cikti", default=str(VERI / "kategori_modeli.joblib"))
    a = p.parse_args()

    X, Y = oku(Path(a.egitim))
    mlb = MultiLabelBinarizer()
    y = mlb.fit_transform(Y)
    model = Pipeline([
        ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=2, max_features=200_000)),
        ("clf", OneVsRestClassifier(LogisticRegression(C=4.0, max_iter=2000, class_weight="balanced"))),
    ])
    model.fit(X, y)
    print(f"Eğitim: {len(X)} örnek, {len(mlb.classes_)} etiket: {list(mlb.classes_)}")

    if Path(a.test).exists():
        Xt, Yt = oku(Path(a.test))
        yt = mlb.transform(Yt)
        tahmin = (model.predict_proba(Xt) >= 0.5).astype(int)
        print(f"Test: {len(Xt)} örnek | mikro F1={f1_score(yt, tahmin, average='micro', zero_division=0):.3f} "
              f"makro F1={f1_score(yt, tahmin, average='macro', zero_division=0):.3f}")
        print(classification_report(yt, tahmin, target_names=list(mlb.classes_), zero_division=0))

    joblib.dump({"pipeline": model, "etiketler": list(mlb.classes_)}, a.cikti)
    print(f"Kaydedildi: {a.cikti}")


if __name__ == "__main__":
    main()
