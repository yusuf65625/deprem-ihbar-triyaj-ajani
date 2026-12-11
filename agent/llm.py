"""Büyük dil modeli bağlantısı. Sağlayıcı .env dosyasındaki LLM_SAGLAYICI ile seçilir.

Ücretsiz seçenekler (OpenAI uyumlu API, `openai` kütüphanesiyle):
  gemini   Google AI Studio ücretsiz API anahtarı   (GEMINI_API_KEY)   varsayılan model gemini-3.8-flash
  groq     Groq ücretsiz API anahtarı                (GROQ_API_KEY)     varsayılan model llama-3.3-70b-versatile
  ollama   Bilgisayarında yerel model, anahtar yok   (—)                varsayılan model qwen3:8b
Ücretli seçenek:
  anthropic  Claude (ANTHROPIC_API_KEY veya `ant auth login`)          varsayılan model claude-opus-5-5

Ajanın gözünden tüm sağlayıcılar aynıdır: `plan_olustur()` bir sözlük, `adim()` ise
içinde text / tool_use / thinking blokları ve stop_reason bulunan bir yanıt döndürür.
Konuşma geçmişi ajan tarafında tek bir (Anthropic tarzı) biçimde tutulur; OpenAI uyumlu
sağlayıcılar için her çağrıda bu biçime çevrilir.
"""

from __future__ import annotations

import json
import os
import re
from types import SimpleNamespace
from typing import Any


class LLMHatasi(RuntimeError):
    """API'ye ulaşılamadı, kota aşıldı, model reddetti vb."""


# =============================================================================
# 1) Claude (Anthropic Messages API)
# =============================================================================

_FALLBACK_DESTEKLI = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}


class ClaudeLLM:
    def __init__(self, model: str | None = None, effort: str | None = None):
        import anthropic

        self._anthropic = anthropic
        self.saglayici = "anthropic"
        self.model = model or os.environ.get("LLM_MODEL") or "claude-opus-5-5"
        self.effort = effort or os.environ.get("LLM_EFFORT", "medium")
        self.istemci = anthropic.AsyncAnthropic()  # SDK geçici hatalarda kendisi yeniden dener
        self.fallback = self.model in _FALLBACK_DESTEKLI and os.environ.get("LLM_FALLBACK", "1") == "1"
        self.toplam_girdi = 0
        self.toplam_cikti = 0

    async def _istek(self, **kw) -> Any:
        a = self._anthropic
        ortak = dict(model=self.model, max_tokens=16000, thinking={"type": "adaptive", "display": "summarized"})
        cikti_ayari = {"effort": self.effort} | kw.pop("output_config", {})
        try:
            if self.fallback:
                r = await self.istemci.beta.messages.create(
                    **ortak, **kw, output_config=cikti_ayari,
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                )
            else:
                r = await self.istemci.messages.create(**ortak, **kw, output_config=cikti_ayari)
        except a.AuthenticationError as e:
            raise LLMHatasi("Kimlik doğrulama başarısız: `ant auth login` çalıştırın veya ANTHROPIC_API_KEY ayarlayın.") from e
        except a.RateLimitError as e:
            raise LLMHatasi("API hız sınırı aşıldı; biraz bekleyip tekrar deneyin.") from e
        except a.APIStatusError as e:
            raise LLMHatasi(f"API hatası ({e.status_code}): {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMHatasi("API'ye bağlanılamadı (ağ bağlantısını kontrol edin).") from e
        self.toplam_girdi += r.usage.input_tokens
        self.toplam_cikti += r.usage.output_tokens
        if r.stop_reason == "refusal":
            raise LLMHatasi("Model bu isteği güvenlik nedeniyle yanıtlamadı (refusal).")
        return r

    async def plan_olustur(self, sistem: str, istek: str, sema: dict) -> dict:
        r = await self._istek(
            system=sistem,
            messages=[{"role": "user", "content": istek}],
            output_config={"format": {"type": "json_schema", "schema": sema}},
        )
        metin = next((b.text for b in r.content if b.type == "text"), "{}")
        return json.loads(metin)

    async def adim(self, sistem: str, mesajlar: list, araclar: list[dict]) -> Any:
        return await self._istek(system=sistem, messages=mesajlar, tools=araclar)


# =============================================================================
# 2) OpenAI uyumlu sağlayıcılar: Gemini, Groq, Ollama (ve OpenAI)
# =============================================================================

SAGLAYICILAR = {
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "anahtar": "GEMINI_API_KEY", "model": "gemini-3.8-flash"},
    "groq": {"base_url": "https://api.groq.com/openai/v1", "anahtar": "GROQ_API_KEY", "model": "llama-3.3-70b-versatile"},
    "ollama": {"base_url": "http://localhost:11434/v1", "anahtar": None, "model": "qwen3:8b"},
    "openai": {"base_url": None, "anahtar": "OPENAI_API_KEY", "model": "gpt-5-mini"},
}

_DUSUNCE = re.compile(r"<think>(.*?)</think>", re.S)


def _sema_sadelestir(sema: Any) -> Any:
    """MCP'nin JSON şemasını tüm OpenAI uyumlu sağlayıcıların kabul edeceği sade biçime indirger.

    `str | None` gibi alanlar anyOf[{string},{null}] olarak gelir; bazı sağlayıcılar (ör. Gemini)
    bunu desteklemez. Bu alanlar zaten zorunlu olmadığı için null seçeneği atılır.
    """
    if isinstance(sema, list):
        return [_sema_sadelestir(x) for x in sema]
    if not isinstance(sema, dict):
        return sema
    if "anyOf" in sema:
        secenekler = [s for s in sema["anyOf"] if s.get("type") != "null"]
        if len(secenekler) == 1:
            yeni = {**{k: v for k, v in sema.items() if k not in ("anyOf", "default")}, **secenekler[0]}
            return _sema_sadelestir(yeni)
    return {
        k: _sema_sadelestir(v)
        for k, v in sema.items()
        if k not in ("title", "additionalProperties", "$schema") and not (k == "default" and v is None)
    }


def _blok(**kw) -> SimpleNamespace:
    return SimpleNamespace(**kw)


class OpenAIUyumluLLM:
    def __init__(self, saglayici: str, model: str | None = None):
        from openai import AsyncOpenAI

        import openai

        self._openai = openai
        ayar = SAGLAYICILAR[saglayici]
        self.saglayici = saglayici
        self.model = model or os.environ.get("LLM_MODEL") or ayar["model"]
        self.effort = os.environ.get("LLM_EFFORT", "-") if saglayici == "gemini" else "-"
        anahtar = os.environ.get(ayar["anahtar"]) if ayar["anahtar"] else "ollama"
        if not anahtar:
            raise LLMHatasi(f"{ayar['anahtar']} tanımlı değil. .env dosyasına ekleyin (README: 'Ücretsiz LLM kurulumu').")
        base_url = os.environ.get("LLM_BASE_URL") or ayar["base_url"]
        # Ücretsiz katmanlarda dakikalık sınırlar düşüktür: 429'da SDK bekleyip yeniden dener
        self.istemci = AsyncOpenAI(api_key=anahtar, base_url=base_url, max_retries=6, timeout=120)
        self.toplam_girdi = 0
        self.toplam_cikti = 0

    # ---- ortak çağrı ----
    async def _istek(self, **kw) -> Any:
        o = self._openai
        if self.saglayici == "gemini" and self.effort in ("low", "medium", "high"):
            kw["reasoning_effort"] = self.effort
        try:
            r = await self.istemci.chat.completions.create(model=self.model, **kw)
        except o.AuthenticationError as e:
            raise LLMHatasi(f"{self.saglayici} API anahtarı geçersiz.") from e
        except o.RateLimitError as e:
            raise LLMHatasi(f"{self.saglayici} ücretsiz kullanım sınırı aşıldı; bir dakika bekleyip tekrar deneyin.") from e
        except o.APIConnectionError as e:
            ek = " Ollama çalışıyor mu? (`ollama serve`)" if self.saglayici == "ollama" else ""
            raise LLMHatasi(f"{self.saglayici} API'sine bağlanılamadı.{ek}") from e
        except o.APIStatusError as e:
            raise LLMHatasi(f"{self.saglayici} API hatası ({e.status_code}): {str(e)[:300]}") from e
        if r.usage:
            self.toplam_girdi += r.usage.prompt_tokens or 0
            self.toplam_cikti += r.usage.completion_tokens or 0
        return r

    # ---- konuşma geçmişini OpenAI biçimine çevirme ----
    @staticmethod
    def _cevir(sistem: str, mesajlar: list) -> list[dict]:
        cikti: list[dict] = [{"role": "system", "content": sistem}]
        for m in mesajlar:
            icerik = m["content"]
            if m["role"] == "user":
                if isinstance(icerik, str):
                    cikti.append({"role": "user", "content": icerik})
                else:  # araç sonuçları
                    for r in icerik:
                        cikti.append({"role": "tool", "tool_call_id": r["tool_use_id"], "content": r["content"]})
            else:
                ham = next((b for b in icerik if getattr(b, "type", "") == "ham_mesaj"), None)
                if ham is not None:
                    # Sağlayıcının döndürdüğü mesaj olduğu gibi geri gönderilir
                    # (Gemini'nin araç çağrılarındaki "thought signature" alanları korunur)
                    cikti.append(ham.mesaj)
                else:
                    metin = "\n".join(b.text for b in icerik if b.type == "text")
                    cagrilar = [
                        {"id": b.id, "type": "function", "function": {"name": b.name, "arguments": json.dumps(b.input, ensure_ascii=False)}}
                        for b in icerik if b.type == "tool_use"
                    ]
                    cikti.append({"role": "assistant", "content": metin or None, **({"tool_calls": cagrilar} if cagrilar else {})})
        return cikti

    async def plan_olustur(self, sistem: str, istek: str, sema: dict) -> dict:
        mesajlar = [{"role": "system", "content": sistem}, {"role": "user", "content": istek}]
        try:
            r = await self._istek(
                messages=mesajlar,
                response_format={"type": "json_schema", "json_schema": {"name": "plan", "schema": sema, "strict": True}},
            )
        except LLMHatasi:
            # json_schema desteklemeyen model: şemayı metin olarak verip JSON iste
            mesajlar[0]["content"] += "\n\nYalnızca şu JSON şemasına uyan bir JSON nesnesi döndür:\n" + json.dumps(sema, ensure_ascii=False)
            r = await self._istek(messages=mesajlar)
        metin = _DUSUNCE.sub("", r.choices[0].message.content or "")
        bas, son = metin.find("{"), metin.rfind("}")
        plan = json.loads(metin[bas : son + 1])
        # Geçersiz araç adlarını ayıkla (küçük modeller bazen uydurur)
        gecerli = set(sema["properties"]["adimlar"]["items"]["properties"]["arac"]["enum"])
        plan["adimlar"] = [
            {"arac": a.get("arac"), "amac": a.get("amac", ""), "kosul": a.get("kosul", "") or ""}
            for a in plan.get("adimlar", []) if a.get("arac") in gecerli
        ]
        plan.setdefault("istek_turu", "ihbar_triyaji")
        plan.setdefault("arac_gerekli", bool(plan["adimlar"]))
        plan.setdefault("basari_kriteri", "-")
        return plan

    async def adim(self, sistem: str, mesajlar: list, araclar: list[dict]) -> Any:
        tools = [
            {"type": "function", "function": {"name": a["name"], "description": a["description"], "parameters": _sema_sadelestir(a["input_schema"])}}
            for a in araclar
        ]
        r = await self._istek(messages=self._cevir(sistem, mesajlar), tools=tools)
        secim = r.choices[0]
        m = secim.message
        bloklar: list[SimpleNamespace] = []
        metin = m.content or ""
        dusunce = getattr(m, "reasoning_content", None) or getattr(m, "reasoning", None)
        for d in _DUSUNCE.findall(metin):
            dusunce = (dusunce or "") + d
        metin = _DUSUNCE.sub("", metin).strip()
        if dusunce:
            bloklar.append(_blok(type="thinking", thinking=str(dusunce).strip()))
        if metin:
            bloklar.append(_blok(type="text", text=metin))
        for c in m.tool_calls or []:
            try:
                girdi = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                girdi = {"_gecersiz_json": c.function.arguments}
            bloklar.append(_blok(type="tool_use", id=c.id, name=c.function.name, input=girdi if isinstance(girdi, dict) else {}))
        ham = m.model_dump(exclude_none=True)
        ham.pop("reasoning_content", None)
        ham.pop("reasoning", None)
        bloklar.append(_blok(type="ham_mesaj", mesaj=ham))
        dur = "tool_use" if m.tool_calls else ("max_tokens" if secim.finish_reason == "length" else "end_turn")
        return SimpleNamespace(content=bloklar, stop_reason=dur)


# =============================================================================
# Fabrika
# =============================================================================

def llm_olustur() -> Any:
    """LLM_SAGLAYICI'ya göre istemci oluşturur. Tanımlı değilse bulunan anahtara göre seçer."""
    saglayici = (os.environ.get("LLM_SAGLAYICI") or "").strip().lower()
    if not saglayici:
        for ad, anahtar in (("gemini", "GEMINI_API_KEY"), ("groq", "GROQ_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY")):
            if os.environ.get(anahtar):
                saglayici = ad
                break
        else:
            raise LLMHatasi(
                "Dil modeli ayarlanmamış. .env dosyasında LLM_SAGLAYICI (gemini, groq, ollama veya anthropic) "
                "ve ilgili API anahtarını tanımlayın. Adımlar README'de: 'Ücretsiz LLM kurulumu'."
            )
    if saglayici == "anthropic":
        return ClaudeLLM()
    if saglayici in SAGLAYICILAR:
        return OpenAIUyumluLLM(saglayici)
    raise LLMHatasi(f"Bilinmeyen LLM_SAGLAYICI: {saglayici}. Seçenekler: gemini, groq, ollama, anthropic, openai")
