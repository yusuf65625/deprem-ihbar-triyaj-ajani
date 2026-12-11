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
            raise H("json_schema desteklenmiyor")
        return _tamamlama('Plan: {"istek_turu": "genel_soru", "arac_gerekli": false, "adimlar": [], "basari_kriteri": "-"}')

    llm._istek = create
    sema = {"properties": {"adimlar": {"items": {"properties": {"arac": {"enum": ["adres_cikar"]}}}}}}
    plan = await llm.plan_olustur("sistem", "soru", sema)
    assert plan["istek_turu"] == "genel_soru" and len(sahte.istekler) == 2
