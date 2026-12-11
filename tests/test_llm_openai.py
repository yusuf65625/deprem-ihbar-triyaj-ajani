"""OpenAI uyumlu sağlayıcı katmanının (Gemini/Groq/Ollama) testleri — ağ kullanmaz.

Sahte bir chat.completions istemcisi gerçek ChatCompletion nesneleri döndürür; ajan gerçek
MCP sunucusuyla çalışır. Böylece mesaj biçimi dönüşümü uçtan uca doğrulanır.
"""

import json

import pytest
from openai.types.chat import ChatCompletion

from agent.ajan import TriyajAjani
from agent.llm import LLMHatasi, OpenAIUyumluLLM, _sema_sadelestir, llm_olustur
from agent.mcp_istemci import MCPIstemci


def _tamamlama(icerik=None, cagrilar=None, bitis="stop"):
    mesaj = {"role": "assistant", "content": icerik}
    if cagrilar:
        mesaj["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": ad, "arguments": json.dumps(arg, ensure_ascii=False)},
             "extra_content": {"google": {"thought_signature": f"imza{i}"}}}
            for i, (ad, arg) in enumerate(cagrilar)
        ]
        bitis = "tool_calls"
    return ChatCompletion.model_validate({
        "id": "x", "object": "chat.completion", "created": 0, "model": "sahte",
        "choices": [{"index": 0, "message": mesaj, "finish_reason": bitis}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


class SahteTamamlamalar:
    def __init__(self, yanitlar):
        self.yanitlar = list(yanitlar)
        self.istekler = []

    async def create(self, **kw):
        self.istekler.append(kw)
        return self.yanitlar.pop(0)


def _llm(monkeypatch, yanitlar):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    llm = OpenAIUyumluLLM("gemini")
    sahte = SahteTamamlamalar(yanitlar)
    llm.istemci.chat.completions = sahte
    return llm, sahte


def test_sema_sadelestirme():
    sema = {"type": "object", "properties": {"il": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "Il"},
                                            "koordinat": {"anyOf": [{"type": "array", "items": {"type": "number"}}, {"type": "null"}]}},
            "additionalProperties": False}
    s = _sema_sadelestir(sema)
    assert s["properties"]["il"] == {"type": "string"}
    assert s["properties"]["koordinat"]["type"] == "array" and "additionalProperties" not in s


def test_saglayici_secimi(monkeypatch):
    for k in ("LLM_SAGLAYICI", "GEMINI_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(LLMHatasi):
        llm_olustur()
    monkeypatch.setenv("GROQ_API_KEY", "x")
    assert llm_olustur().saglayici == "groq"
    monkeypatch.setenv("LLM_SAGLAYICI", "ollama")
    assert llm_olustur().model == "qwen3:8b"
    monkeypatch.setenv("LLM_SAGLAYICI", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMHatasi, match="GEMINI_API_KEY"):
        llm_olustur()


async def test_uctan_uca_gemini_bicimi(monkeypatch):
    plan = {"istek_turu": "ihbar_triyaji", "arac_gerekli": True, "basari_kriteri": "kayıt",
            "adimlar": [{"arac": "adres_cikar", "amac": "adres", "kosul": ""}, {"arac": "uydurma_arac", "amac": "-", "kosul": ""}]}
    metin = "Lale apartmanından ses geliyor Odabaşında"
    llm, sahte = _llm(monkeypatch, [
        _tamamlama(json.dumps(plan)),
        _tamamlama(cagrilar=[("adres_cikar", {"metin": metin}), ("aciliyet_siniflandir", {"metin": metin})]),
        _tamamlama(cagrilar=[("tekrar_ihbar_eslestir", {"metin": metin})]),
        _tamamlama("<think>eşleşme mükerrer</think>IHB-0001 ile mükerrer, ana kayda bağlanmalı."),
    ])
    async with MCPIstemci() as mcp:
        d = await TriyajAjani(llm, mcp).calistir(metin)

    assert d.plan["adimlar"] == [{"arac": "adres_cikar", "amac": "adres", "kosul": ""}]  # uydurma araç ayıklandı
    assert d.cagrilan_araclar == ["adres_cikar", "aciliyet_siniflandir", "tekrar_ihbar_eslestir"]
    assert d.bitis_nedeni == "tamamlandi" and d.nihai_yanit.startswith("IHB-0001")
    # Araç şemaları OpenAI biçiminde gönderildi
    assert sahte.istekler[1]["tools"][0]["type"] == "function"
    # 3. istekte: asistan mesajı imzalarıyla birlikte geri gönderildi, araç sonuçları "tool" rolünde
    gecmis = sahte.istekler[2]["messages"]
    asistan = next(m for m in gecmis if m["role"] == "assistant")
    assert asistan["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "imza0"
    araclar = [m for m in gecmis if m["role"] == "tool"]
    assert len(araclar) == 2 and json.loads(araclar[0]["content"])["durum"] == "eksik"


async def test_json_schema_desteklenmezse_metinle_plan(monkeypatch):
    from agent.llm import LLMHatasi as H

    llm, sahte = _llm(monkeypatch, [])

    async def create(**kw):
        sahte.istekler.append(kw)
        if "response_format" in kw:
            raise H("json_schema desteklenmiyor", 400)
        return _tamamlama('Plan: {"istek_turu": "genel_soru", "arac_gerekli": false, "adimlar": [], "basari_kriteri": "-"}')

    llm._istek = create
    sema = {"properties": {"adimlar": {"items": {"properties": {"arac": {"enum": ["adres_cikar"]}}}}}}
    plan = await llm.plan_olustur("sistem", "soru", sema)
    assert plan["istek_turu"] == "genel_soru" and len(sahte.istekler) == 2


# ---- Kota (429) yönetimi -------------------------------------------------------

def _kota_hatasi(mesaj, kota_id, gecikme="33s"):
    import httpx2 as httpx
    from openai import RateLimitError

    govde = [{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": mesaj,
                        "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                     "violations": [{"quotaId": kota_id, "quotaValue": "20"}]},
                                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": gecikme}]}}]
    yanit = httpx.Response(429, request=httpx.Request("POST", "https://ornek"))
    return RateLimitError("429", response=yanit, body=govde)


async def test_dakikalik_sinirda_bekleyip_yeniden_dener(monkeypatch):
    import agent.llm as L

    beklemeler = []

    async def sahte_uyku(sn):
        beklemeler.append(sn)

    monkeypatch.setattr(L.asyncio, "sleep", sahte_uyku)
    monkeypatch.setenv("LLM_ISTEK_ARALIGI", "0")
    llm, sahte = _llm(monkeypatch, [])
    yanitlar = [_kota_hatasi("Quota exceeded. Please retry in 12.5s.", "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"),
                _tamamlama("tamam")]

    async def create(**kw):
        sahte.istekler.append(kw)
        y = yanitlar.pop(0)
        if isinstance(y, Exception):
            raise y
        return y

    sahte.create = create
    r = await llm._istek(messages=[])
    assert r.choices[0].message.content == "tamam" and len(sahte.istekler) == 2
    assert beklemeler == [13.5]  # sunucunun önerdiği süre + 1 sn


async def test_gunluk_kota_dolunca_ayrintili_hata_ve_yeniden_deneme_yok(monkeypatch):
    monkeypatch.setenv("LLM_ISTEK_ARALIGI", "0")
    llm, sahte = _llm(monkeypatch, [])

    async def create(**kw):
        sahte.istekler.append(kw)
        raise _kota_hatasi("You exceeded your current quota. limit: 20, model: gemini-3.8-flash",
                           "GenerateRequestsPerDayPerProjectPerModel-FreeTier")

    sahte.create = create
    with pytest.raises(LLMHatasi) as h:
        await llm._istek(messages=[])
    assert len(sahte.istekler) == 1 and h.value.kod == 429
    assert "PerDay" in str(h.value) and "Günlük kota" in str(h.value)


async def test_kota_hatasinda_plan_yedek_yola_gecmez(monkeypatch):
    """429 durumunda 'json_schema desteklenmiyor' yedeğine geçip kotayı ikinci kez harcamamalı."""
    llm, _ = _llm(monkeypatch, [])
    cagri = []

    async def istek(**kw):
        cagri.append(kw)
        raise LLMHatasi("kota", 429)

    llm._istek = istek
    sema = {"properties": {"adimlar": {"items": {"properties": {"arac": {"enum": ["adres_cikar"]}}}}}}
    with pytest.raises(LLMHatasi):
        await llm.plan_olustur("s", "i", sema)
    assert len(cagri) == 1
