"""Triyaj ajanı: Planla → Araç seç ve çağır (MCP) → Gözlemle → Görev tamam mı? döngüsü.

Şekil 1'deki referans mimarinin karşılığı:
  User Request            -> calistir(istek)
  Planning & Decision     -> _planla() (yapılandırılmış plan) + her turda LLM kararı
  MCP Client / Server     -> MCPIstemci.cagir() (tools/call)
  Observation             -> araç sonuçları tool_result olarak modele döner, GorevDurumu'na yazılır
  Task Completed? No/Retry-> _tamamlanma_kontrolu() + hata/yeniden deneme kuralları
  Final Response          -> durum.nihai_yanit
Araçların sırası kodda sabit değildir; hangi aracın ne zaman çağrılacağına model,
isteğe ve ara sonuçlara bakarak karar verir.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from .durum import AdimKaydi, GorevDurumu
from .llm import LLMHatasi
from .mcp_istemci import AracSonucu, MCPIstemci

AZAMI_TUR = 12
AZAMI_ARDISIK_HATA = 2

SISTEM = """Sen deprem sonrası sosyal medya ihbarlarını (Türkçe tweet'ler) triyaj eden bir yapay zekâ ajanısın.
Araçların bir MCP sunucusundan geliyor. Kullanıcının isteğini anla, gereken araçları seç ve çağır,
her sonucu değerlendirip sonraki adıma karar ver, görev bitince kısa ve net bir Türkçe yanıt ver.

Karar ilkeleri:
- Yalnızca gereken araçları çağır. Araç gerektirmeyen bir soruyu (ör. sistemin nasıl çalıştığı) doğrudan yanıtla.
- İhbar triyajında adres ve aciliyet analizi birbirinden bağımsızdır; ikisini aynı turda çağırabilirsin.
- Adres eksikse ('durum' eksik veya adres_yok) önce tekrar_ihbar_eslestir ile önceki ihbarlardan tamamlamayı dene;
  tamamlanan adresi koordinat_dogrula ile doğrula. Adres yeterliyse yine de mükerrer kontrolü yap.
- Adres hâlâ çözülemiyorsa (il/ilçe yok, eşleşme yok ya da koordinat_dogrula 'belirsiz'/'tutarsiz'/'bulunamadi')
  tahmin yürütme ve öneri/aday listesinden kendin adres seçme. İhbar ACIL_MUDAHALE veya IHTIYAC niteliğindeyse
  adres_netlestir ile kullanıcıya bir kez sor. 'tamamlandi' dönerse o adresle kaydet ve gerekçede adresin
  kullanıcıdan geldiğini yaz; 'yanit_yok' ya da 'dogrulanamadi' dönerse ihbarı DOGRULANAMADI kuyruğuna kaydet
  ve teyit ekibinin neyi sorması gerektiğini belirt.
- 'mukerrer' eşleşme varsa yeni kayıt açma; MUKERRER kuyruğuna ana ihbarın kimliğiyle bağla. Yeni ihbar
  yeni bilgi içeriyorsa (ör. ses kesildi, yeni yaşam belirtisi) yanıtında vurgula.
- Bölge dışı veya ihtiyaç içermeyen mesajlar ALAKASIZ kuyruğuna gider.
- ACIL_MUDAHALE veya IHTIYAC kuyruğuna kaydettiğin her ihbar için ekip_ata çağır (MUKERRER, DOGRULANAMADI ve
  ALAKASIZ için çağırma). ekip_ata 'kapasite_dolu' dönerse yeniden planla:
  * aciliyet KRITIK veya YUKSEK ise 'alternatifler' içinden tahmini varışı en kısa ekibi ekip_id ile ata
    (tahmini varış 120 dakikadan uzunsa beklemeye al);
  * aciliyet ORTA veya DUSUK ise alternatif ekip çekme, beklemeye_al=true ile bekleme listesine al.
    Başka bölgelerin ekipleri oradaki kritik vakalar için korunmalıdır.
  Yanıtında atanan ekibi, mesafeyi/tahmini varışı ya da bekleme sırasını ve bu kararın gerekçesini yaz.
- Bir araç hata verirse mesajı oku: geçici hataysa bir kez yeniden dene, geçersiz girdiyse düzelt,
  iş kuralı reddiyse önerilen alternatif yolu izle. Başaramazsan durumu kullanıcıya açıkça bildir.
- Kullanıcı yalnızca analiz istiyorsa (ör. "sadece aciliyetini söyle") kayıt yapma.
- Kişisel verileri (isim, telefon) yanıtında tekrar etme.
- Triyaj yanıtında: kuyruk, aciliyet, doğrulanmış adres, kayıt kimliği, ekip ataması ve verdiğin kararların
  gerekçesi olsun."""

PLAN_SISTEMI = """Bir deprem ihbar triyaj ajanının planlama adımısın. Kullanıcı isteğini sınıflandır ve
MCP üzerinden keşfedilen araçlarla kısa bir plan çıkar. Ara sonuçlara bağlı adımlar için 'kosul'
alanına koşulu yaz (ör. "adres eksikse"); her durumda yapılacak adımlar için 'kosul' boş string olsun.
Araç gerekmeyen isteklerde 'adimlar' boş, 'arac_gerekli' false olsun.

Keşfedilen araçlar:
{araclar}"""


def _plan_semasi(arac_adlari: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "istek_turu": {"type": "string", "enum": ["ihbar_triyaji", "tekil_analiz", "kuyruk_sorgusu", "genel_soru", "gecersiz_istek"]},
            "arac_gerekli": {"type": "boolean"},
            "adimlar": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "arac": {"type": "string", "enum": arac_adlari},
                        "amac": {"type": "string"},
                        "kosul": {"type": "string"},
                    },
                    "required": ["arac", "amac", "kosul"],
                    "additionalProperties": False,
                },
            },
            "basari_kriteri": {"type": "string"},
        },
        "required": ["istek_turu", "arac_gerekli", "adimlar", "basari_kriteri"],
        "additionalProperties": False,
    }


Bildirim = Callable[[str, dict], None]


class TriyajAjani:
    def __init__(self, llm: Any, mcp: MCPIstemci, bildir: Bildirim | None = None, planlama: bool = True):
        self.llm = llm
        self.mcp = mcp
        self.bildir = bildir or (lambda tur, veri: None)
        self.planlama = planlama
        self.araclar: list[dict] = []

    async def hazirla(self) -> list[str]:
        """Araç keşfi (tools/list). Araç listesi kodda sabit değildir; sunucudan öğrenilir."""
        tanimlar = await self.mcp.araclari_kesfet()
        self.araclar = [t.anthropic_bicimi() for t in tanimlar]
        self.bildir("kesif", {"araclar": [(t.ad, t.aciklama.split("\n")[0]) for t in tanimlar]})
        return [t.ad for t in tanimlar]

    # ------------------------------------------------------------------ planlama
    async def _planla(self, durum: GorevDurumu) -> None:
        if not self.planlama:
            return
        liste = "\n".join(f"- {a['name']}: {a['description'].splitlines()[0]}" for a in self.araclar)
        try:
            durum.plan = await self.llm.plan_olustur(
                PLAN_SISTEMI.format(araclar=liste), durum.istek, _plan_semasi([a["name"] for a in self.araclar])
            )
        except LLMHatasi:
            raise
        except Exception as e:  # plan üretilemezse ajan plansız (tamamen reaktif) devam eder
            durum.plan = None
            self.bildir("uyari", {"mesaj": f"Plan oluşturulamadı ({type(e).__name__}); plansız devam ediliyor."})
            return
        self.bildir("plan", durum.plan)

    # ------------------------------------------------------------------ tamamlanma
    def _tamamlanma_kontrolu(self, durum: GorevDurumu) -> str | None:
        """Görev tamam mı? Planda koşulsuz olup çalışmamış adım varsa modele bir kez sorar."""
        if durum.kontrol_yapildi or not durum.plan or not durum.plan.get("arac_gerekli"):
            return None
        eksik = [
            a["arac"] for a in durum.plan.get("adimlar", [])
            if not a.get("kosul", "").strip() and a["arac"] not in durum.basarili_araclar
        ]
        eksik = list(dict.fromkeys(eksik))
        if not eksik:
            return None
        return (
            "[Tamamlanma kontrolü] Planda koşulsuz olarak yer alan şu adımlar başarıyla çalışmadı: "
            f"{', '.join(eksik)}. Başarı kriteri: {durum.plan.get('basari_kriteri', '-')}. "
            "Görev gerçekten tamamlandıysa bu adımların neden gerekmediğini bir cümleyle belirterek nihai yanıtı ver; "
            "tamamlanmadıysa eksik adımları şimdi uygula."
        )

    # ------------------------------------------------------------------ araç çağrısı
    async def _arac_cagir(self, tur: int, blok: Any) -> AracSonucu:
        self.bildir("arac_cagrisi", {"tur": tur, "arac": blok.name, "argumanlar": blok.input})
        sonuc: AracSonucu = await self.mcp.cagir(blok.name, dict(blok.input))
        self.bildir("arac_sonucu", {"tur": tur, "arac": blok.name, "basarili": sonuc.basarili,
                                    "veri": sonuc.veri, "hata": sonuc.hata, "sure_ms": sonuc.sure_ms})
        return sonuc

    def _gozlem(self, tur: int, blok: Any, sonuc: AracSonucu, durum: GorevDurumu) -> dict:
        """Araç sonucunu duruma işler ve modele dönecek tool_result bloğunu üretir."""
        durum.adim_ekle(AdimKaydi(tur, blok.name, dict(blok.input), sonuc.basarili, sonuc.veri, sonuc.hata, sonuc.sure_ms))
        icerik = sonuc.model_icin_metin()
        if not sonuc.basarili and durum.ardisik_hata.get(blok.name, 0) >= AZAMI_ARDISIK_HATA:
            icerik += (
                f"\n[Ajan notu] {blok.name} art arda {durum.ardisik_hata[blok.name]} kez başarısız oldu. "
                "Aynı çağrıyı tekrarlama; alternatif bir yol izle veya durumu kullanıcıya bildir."
            )
        return {"type": "tool_result", "tool_use_id": blok.id, "content": icerik, "is_error": not sonuc.basarili}

    # ------------------------------------------------------------------ ana döngü
    async def calistir(self, istek: str) -> GorevDurumu:
        if not self.araclar:
            await self.hazirla()
        durum = GorevDurumu(istek=istek)
        try:
            await self._planla(durum)
            icerik = istek
            if durum.plan:
                icerik += (
                    "\n\n[Ön plan — gözlemlere göre değiştirebilirsin]\n"
                    + "\n".join(
                        f"{i}. {a['arac']}: {a['amac']}" + (f" (koşul: {a['kosul']})" if a["kosul"] else "")
                        for i, a in enumerate(durum.plan.get("adimlar", []), 1)
                    )
                )
            mesajlar: list[dict] = [{"role": "user", "content": icerik}]

            for tur in range(1, AZAMI_TUR + 1):
                durum.tur_sayisi = tur
                yanit = await self.llm.adim(SISTEM, mesajlar, self.araclar)
                # Yanıt olduğu gibi geçmişe eklenir (thinking blokları dahil; değiştirilmez)
                mesajlar.append({"role": "assistant", "content": yanit.content})
                cagrilar = [b for b in yanit.content if b.type == "tool_use"]
                for b in yanit.content:
                    if b.type == "thinking" and getattr(b, "thinking", ""):
                        self.bildir("dusunce", {"tur": tur, "metin": b.thinking})
                    elif b.type == "text" and b.text.strip() and cagrilar:  # araçlar arası ara açıklama
                        self.bildir("metin", {"tur": tur, "metin": b.text})

                if not cagrilar:
                    metin = "\n".join(b.text for b in yanit.content if b.type == "text").strip()
                    kontrol = self._tamamlanma_kontrolu(durum)
                    if kontrol:
                        durum.kontrol_yapildi = True
                        self.bildir("kontrol", {"tur": tur, "mesaj": kontrol})
                        mesajlar.append({"role": "user", "content": kontrol})
                        continue
                    durum.nihai_yanit = metin or "(Model boş yanıt döndürdü.)"
                    durum.bitis_nedeni = "tamamlandi"
                    break

                # Aynı turdaki bağımsız çağrılar paralel çalıştırılır; sonuçlar tek mesajda döner
                sonuclar = await asyncio.gather(*(self._arac_cagir(tur, b) for b in cagrilar))
                # Gözlemler, çağrıların modelin istediği sırayla duruma işlenir (tamamlanma sırasından bağımsız)
                gozlemler = [self._gozlem(tur, b, r, durum) for b, r in zip(cagrilar, sonuclar)]
                mesajlar.append({"role": "user", "content": gozlemler})
            else:
                durum.bitis_nedeni = "azami_tur"
                durum.nihai_yanit = (
                    f"Görev {AZAMI_TUR} turda tamamlanamadı ve güvenlik amacıyla durduruldu. "
                    f"Çağrılan araçlar: {', '.join(durum.cagrilan_araclar) or 'yok'}."
                )
        except LLMHatasi as e:
            durum.bitis_nedeni = "llm_hatasi"
            durum.llm_hata_kodu = e.kod
            durum.nihai_yanit = f"Dil modeline ulaşılamadı: {e}"
        self.bildir("bitti", {"durum": durum})
        return durum
