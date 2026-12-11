"""Değerlendirme betiği: LLM hatasının gösterilmesi, kota hatasında durma, sonuç birleştirme."""

import json

from agent.durum import GorevDurumu
from agent.llm import LLMHatasi
from eval import calistir as C

KOTA_MESAJI = ("gemini kota sınırı (gemini-3.8-flash). Günlük kota dolmuş. Sunucunun yanıtı: "
               "You exceeded your current quota | GenerateRequestsPerDayPerProjectPerModel-FreeTier 20")


def _senaryo(no, **beklenen):
    return {"no": no, "kategori": "Tek araç", "baslik": f"s{no}", "istek": f"istek {no}",
            "beklenen": beklenen or {"zorunlu_araclar": ["kuyruk_ozeti"]}}


def _sonuc(no, basarili, bitis="tamamlandi", model="gemini / gemini-3.5-flash-lite"):
    return {"senaryo": _senaryo(no), "basarili": basarili, "notlar": [] if basarili else ["x"],
            "durum": {"bitis_nedeni": bitis, "adimlar": [], "tur_sayisi": 1}, "model": model}


def test_llm_hatasinda_gercek_mesaj_notta_gorunur():
    d = GorevDurumu(istek="x", bitis_nedeni="llm_hatasi", llm_hata_kodu=429,
                    nihai_yanit=f"Dil modeline ulaşılamadı: {KOTA_MESAJI}")
    basarili, notlar = C.degerlendir(_senaryo(2, zorunlu_araclar=["adres_cikar"], kuyruk="ACIL_MUDAHALE"), d)
    assert not basarili and len(notlar) == 1
    assert notlar[0].startswith("LLM hatası: gemini kota sınırı") and "PerDay" in notlar[0]
    assert "|" not in notlar[0]  # tablo hücresini bozmasın


def test_birlestir_iyi_sonucu_kota_hatasiyla_ezmez():
    eski = [_sonuc(1, True), _sonuc(2, False, "llm_hatasi")]
    yeni = [_sonuc(2, True), _sonuc(1, False, "llm_hatasi"), _sonuc(3, True)]
    sonuc = C.birlestir(eski, yeni)
    assert [r["senaryo"]["no"] for r in sonuc] == [1, 2, 3]
    assert sonuc[0]["basarili"] and sonuc[1]["basarili"]  # 1 korundu, 2 güncellendi


class KotasiBitmisLLM:
    saglayici, model = "gemini", "gemini-3.5-flash-lite"
    toplam_girdi = toplam_cikti = 0

    def __init__(self):
        self.cagri = 0

    async def plan_olustur(self, *a):
        self.cagri += 1
        raise LLMHatasi(KOTA_MESAJI, 429)

    async def adim(self, *a):
        self.cagri += 1
        raise LLMHatasi(KOTA_MESAJI, 429)


async def test_kota_hatasinda_kalan_senaryolar_atlanir_ve_devam_komutu_yazilir(monkeypatch, tmp_path, capsys):
    llm = KotasiBitmisLLM()
    monkeypatch.setattr(C, "llm_olustur", lambda: llm)
    monkeypatch.setattr(C, "_env_yukle", lambda: None)  # geliştiricinin .env'i testi etkilemesin
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("EVAL_BEKLEME", raising=False)
    # Önceki çalıştırmadan senaryo 6'nın iyi sonucu var: korunmalı.
    (tmp_path / "sonuclar.json").write_text(json.dumps([_sonuc(6, True)]), encoding="utf-8")

    sonuclar = await C.main([1, 2, 6, 10], cikti=tmp_path)

    assert llm.cagri == 1  # ilk senaryoda durdu, diğerleri için istek atılmadı
    assert [r["senaryo"]["no"] for r in sonuclar] == [1, 6]
    assert sonuclar[1]["basarili"]
    cikti = capsys.readouterr().out
    assert "LLM: gemini / gemini-3.5-flash-lite (varsayılan)" in cikti
    assert "Atlanan senaryolar: 2 6 10" in cikti
    assert "python -m eval.calistir 1 2 6 10" in cikti
    md = (tmp_path / "sonuclar.md").read_text(encoding="utf-8")
    assert "PerDay" in md and "`gemini / gemini-3.5-flash-lite`" in md


def test_dusuk_kotali_model_uyarisi(monkeypatch):
    from agent.llm import OpenAIUyumluLLM, model_bilgisi, model_uyarisi

    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("LLM_MODEL", "gemini-3.8-flash")
    llm = OpenAIUyumluLLM("gemini")
    assert "LLM_MODEL" in model_bilgisi(llm)
    assert "20 istek/gün" in model_uyarisi(llm) and "LLM_MODEL=gemini-3.5-flash-lite" in model_uyarisi(llm)
    monkeypatch.delenv("LLM_MODEL")
    assert model_uyarisi(OpenAIUyumluLLM("gemini")) is None


def test_ekip_sonucu_ve_beklentisi():
    from agent.durum import AdimKaydi

    adimlar = [{"arac": "ekip_ata", "basarili": True, "sonuc": {"atandi": False, "durum": "kapasite_dolu"}},
               {"arac": "ekip_ata", "basarili": True, "sonuc": {"atandi": True, "bolge_disi_destek": True}}]
    assert C.ekip_sonucu(adimlar) == "atandi_alternatif"
    assert C.ekip_sonucu(adimlar[:1]) == "kapasite_dolu"
    assert C.ekip_sonucu([]) is None

    d = GorevDurumu(istek="x", bitis_nedeni="tamamlandi")
    for a in adimlar[:1]:
        d.adim_ekle(AdimKaydi(**{f: None for f in AdimKaydi.__dataclass_fields__} | {"arac": a["arac"], "basarili": True, "sonuc": a["sonuc"]}))
    basarili, notlar = C.degerlendir(_senaryo(11, ekip="atandi_alternatif"), d)
    assert not basarili and notlar == ["ekip kapasite_dolu (beklenen atandi_alternatif)"]
