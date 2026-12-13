# Deprem İhbar Triyaj Ajanı (MCP Tabanlı Agentic AI)

BYM452 Doğal Dil İşleme dersi projesi. Deprem sonrası sosyal medyada paylaşılan Türkçe yardım
ihbarlarını (tweet) okuyup **adresini çıkaran, aciliyetini belirleyen, önceki ihbarlarla
eşleştiren, adresi gerçek idari birimlerle doğrulayan ve doğru kuyruğa kaydeden** bir yapay zekâ ajanı.

## Problem

6 Şubat 2023 Kahramanmaraş depremlerinden sonra yüz binlerce yardım çağrısı sosyal medyada paylaşıldı.
Bu mesajlar serbest biçimliydi ("Odabaşında Lale apt'tan ses geliyor"), aynı enkaz için onlarca kez
tekrarlandı, adresleri sık sık eksik ya da yanlıştı ve telefon numarası gibi kişisel veriler içeriyordu.
Gönüllü ekipler bunları elle ayıklamak zorunda kaldı. Bu proje o ayıklama (triyaj) işini yapan bir ajandır:
her ihbar için hangi adımların gerektiğine ara sonuçlara bakarak **kendisi karar verir**.

## Mimari

```
 Kullanıcı isteği (ihbar metni / soru)
        │
        ▼
 ┌──────────────────────────────────────────────┐
 │ AI Agent (agent/ajan.py)  —  LLM: Gemini/...  │
 │  1. Planlama: yapılandırılmış JSON plan       │  ◄── araç listesi MCP'den keşfedilir
 │  2. Karar: hangi araç(lar), hangi argümanlar  │
 │  4. Gözlem → GorevDurumu (state)              │
 │  5. Görev tamam mı? (tamamlanma kontrolü)     │── Hayır / Yeniden dene ──┐
 └──────────────────────────────────────────────┘                          │
        │ 3. MCP Client (agent/mcp_istemci.py)  ◄───────────────────────────┘
        │    tools/list · tools/call  (JSON-RPC, stdio)
        ▼
 ┌──────────────────────────────────────────────┐
 │ MCP Server: deprem-triyaj (server/, FastMCP)  │
 │  adres_cikar · aciliyet_siniflandir ·         │
 │  tekrar_ihbar_eslestir · koordinat_dogrula ·  │
 │  adres_netlestir · ihbar_kaydet · ekip_ata ·  │
 │  kuyruk_ozeti                                 │
 └──────────────────────────────────────────────┘
        │  adres_netlestir: sunucu → istemci → kullanıcı
        │  (MCP elicitation: "Hangi il/ilçe?")
        ▼
 Nihai yanıt: kuyruk, aciliyet, doğrulanmış adres, kayıt kimliği, ekip ataması, gerekçe
```

Şartnamedeki her gereksinimin karşılığı:

| Gereksinim | Nerede |
|---|---|
| LLM entegrasyonu | `agent/llm.py`: Gemini (varsayılan, ücretsiz), Groq, Ollama (yerel) veya Claude; `.env` ile seçilir |
| MCP Server (≥3 araç) | `server/triyaj_server.py` — 8 araç, FastMCP |
| MCP Client | `agent/mcp_istemci.py` — sunucuyu stdio alt süreci olarak başlatır; sunucunun kullanıcıdan bilgi isteklerini (elicitation) kullanıcıya iletir |
| Tool Discovery | `TriyajAjani.hazirla()` → `tools/list`; araç adları kodda sabit değil |
| Dynamic Tool Selection | Her turda model, isteğe ve önceki sonuçlara göre araç seçer; ekip dolunca yeniden planlar, adres çözülemezse kullanıcıya sorar |
| Planning | `_planla()` — araç adları enum olan JSON şemasıyla plan; koşullu adımlar |
| State Management | `agent/durum.py` — plan, adımlar, bulgular, ardışık hata sayaçları |
| Agent Loop | `calistir()` — azami 12 tur; aynı turdaki bağımsız çağrılar paralel |
| Termination | Model araç çağırmayı bırakınca + planlanan koşulsuz adım eksikse bir kez "görev tamam mı?" kontrolü |
| Error Handling | Araç hataları `is_error` ile modele döner; 2 ardışık hatada alternatif yol notu; zaman aşımı; LLM API hataları; sunucuda iş kuralı doğrulaması |

## MCP Araçları

| Araç | Ne yapar | NLP yöntemi |
|---|---|---|
| `adres_cikar` | İl, ilçe, mahalle, sokak/cadde, bina, no, kat, koordinat çıkarır; telefon ve kullanıcı adlarını maskeler; tamlık puanı ve eksik alanları verir | Kural + sözlük tabanlı NER, Türkçe normalizasyon (İ/ı, ASCII katlama), hal eki ayıklama ("Odabaşında" → Odabaşı), bulanık eşleştirme |
| `aciliyet_siniflandir` | 11 ihtiyaç kategorisi (Afet Harita etiketleriyle aynı) ve KRITIK…ALAKASIZ aciliyet seviyesi, gerekçeleriyle | Kök/önek sözlüğü + yaşam belirtisi, kırılgan grup ve süre sinyalleri; isteğe bağlı TF-IDF + Lojistik Regresyon modeli (hibrit) |
| `tekrar_ihbar_eslestir` | Kayıtlı ihbarlarla mükerrerlik tespiti ve eksik adres tamamlama önerisi | Karakter n-gram (3-5) TF-IDF kosinüs + adres alanı bulanık benzerliği |
| `koordinat_dogrula` | İl-ilçe-mahalle tutarlılığı: dogrulandi / kismi / belirsiz / tutarsiz / bolge_disi; koordinat | Gazetteer (11 il, 124 ilçe, seçili mahalleler) ile kesin kontrol, tahmin yürütmez |
| `adres_netlestir` | Adres hâlâ çözülemiyorsa kullanıcıya il/ilçe/mahalleyi sorar, yanıtı doğrular; geçersizse bir kez daha sorar | MCP elicitation (2026-07-28 protokolünde `InputRequiredResult`); yanıt gazetteer ile doğrulanır, soruda kişisel veri maskelenir |
| `ihbar_kaydet` | İhbarı ACIL_MUDAHALE / IHTIYAC / DOGRULANAMADI / MUKERRER / ALAKASIZ kuyruğuna yazar | İş kuralı: doğrulanmamış adres acil kuyruğa giremez |
| `ekip_ata` | Sınırlı kapasiteli arama-kurtarma / sağlık / lojistik ekiplerinden atama yapar. İlçedeki ekipler doluysa atama yapmaz; en yakın boş alternatifleri (mesafe, tahmini varış) listeler | Ekip türü kuyruk ve kategorilerden; haversine mesafe. Başka bölgeden ekip mi, bekleme listesi mi kararı ajanındır |
| `kuyruk_ozeti` | Kuyruk ve aciliyet dağılımı, son kayıtlar, ekip doluluğu ve bekleme listesi | — |

## Dinamik karar örnekleri

Ajan araçları sabit bir sırayla çalıştırmaz. Aynı "triyaj et" isteği, ara sonuca göre farklı yollara gider:

* **Tam adres** → adres + aciliyet (paralel) → doğrula → mükerrer kontrolü → `ACIL_MUDAHALE`
* **Eksik adres** ("Lale apartmanından ses geliyor Odabaşında") → `adres_cikar` "eksik" der →
  ajan `tekrar_ihbar_eslestir` çağırır → önceki IHB-0001 ile eşleşir, il/ilçe/sokak tamamlanır → `MUKERRER`
* **Eksik adres, eşleşme yok** ("Cumhuriyet mahallesinde çadır lazım") → `koordinat_dogrula` "belirsiz"
  (3 ilçede Cumhuriyet mahallesi var) → ajan tahmin etmez → `DOGRULANAMADI`
* **Tutarsız adres** ("Kahramanmaraş Odabaşı Mahallesi") → doğrulama "tutarsiz" (Odabaşı Antakya'da) → ajan
  öneriyi kendisi seçmez, kullanıcıya sorar; yanıt yoksa teyit kuyruğu (`DOGRULANAMADI`)
* **Adres hiç yok, eşleşme yok** ("Çınar apartmanının yanındaki binada enkaz var") → `adres_netlestir`
  kullanıcıya "Hangi il/ilçe?" diye sorar → yanıt doğrulanırsa o adresle `ACIL_MUDAHALE` + ekip ataması
* **Ekip kapasitesi dolu** → `ekip_ata` "kapasite_dolu" ve alternatifleri döner → ajan yeniden planlar:
  KRITIK/YUKSEK ihbara en yakın ilçeden ekip çeker (ör. Onikişubat dolu → Türkoğlu, 24 km);
  ORTA/DUSUK ihtiyacı bekleme listesine alır (diğer bölgelerin ekipleri kritik vakalara saklanır)
* **Geçici araç hatası** → ajan bir kez yeniden dener; iş kuralı reddinde önerilen alternatif kuyruğu kullanır
* **Genel soru / boş istek** → hiç araç çağırmadan yanıt verir

## Kurulum (adım adım)

**1. Python 3.11 veya üstü kurulu olsun.** Kontrol: `python --version`

**2. Repoyu indirin ve sanal ortam kurun**

```bash
git clone https://github.com/yusuf65625/deprem-ihbar-triyaj-ajani.git
cd deprem-ihbar-triyaj-ajani
python -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**3. Ayar dosyasını oluşturun**

```bash
cp .env.example .env        # Windows: copy .env.example .env
```

**4. Bir dil modeli seçin** (aşağıdaki "Ücretsiz LLM kurulumu" bölümü). En kolayı Gemini'dir.

**5. Kurulumu doğrulayın**

```bash
pytest                      # 65 test; API anahtarı gerekmez
python main.py --senaryo 3  # gerçek modelle bir senaryo
```

## Ücretsiz LLM kurulumu

Ajan hangi modelle çalışırsa çalışsın aynı MCP araçlarını ve aynı karar döngüsünü kullanır.
Sağlayıcıyı `.env` içindeki `LLM_SAGLAYICI` satırı belirler.

### Seçenek A: Google Gemini (önerilen, ücretsiz)

1. https://aistudio.google.com/apikey adresine Google hesabınızla girin.
2. **Create API key** düğmesine basın ve anahtarı kopyalayın. Kredi kartı gerekmez.
3. `.env` dosyasında:
   ```
   LLM_SAGLAYICI=gemini
   GEMINI_API_KEY=buraya_anahtarınız
   ```
Varsayılan model `gemini-3.5-flash-lite`. Ücretsiz katmanda sınırı en geniş modellerden biridir
(yaklaşık 15 istek/dakika, 500 istek/gün). Bir senaryo 4-8 istek kullanır, yani 13 senaryonun
tamamı rahatça sığar. `gemini-3.8-flash` ücretsiz katmanda yalnızca 5 istek/dakika ve **20 istek/gün**
verir; bir iki senaryoda biter, bu yüzden varsayılan yapılmadı. Sınırlar Google tarafından
değiştirilebilir; güncel değerler: https://ai.google.dev/gemini-api/docs/rate-limits

Ajan, dakikalık sınıra takılmamak için Gemini isteklerini kendiliğinden en az 4,5 saniye arayla
gönderir (`LLM_ISTEK_ARALIGI` ile değiştirilebilir). Dakikalık sınır aşılırsa sunucunun söylediği
kadar bekleyip bir kez daha dener; günlük kota bittiyse hemen durur ve Google'ın verdiği gerçek
hata mesajını gösterir.

Not: Ücretsiz katmanda gönderilen veriler Google tarafından ürün geliştirme amacıyla kullanılabilir;
bu yüzden yalnızca anonim / sentetik ihbarlarla çalışın (sunucu zaten telefon numaralarını maskeler).

**"Kullanım sınırı aşıldı" (429) hatası alırsanız:**
1. `git pull` ile son sürümü alın.
2. `.env` içinde `LLM_MODEL=` satırı varsa silin ya da `LLM_MODEL=gemini-3.5-flash-lite` yapın.
3. Hata mesajındaki "Sunucunun yanıtı" kısmına bakın. `PerDay` / günlük kota yazıyorsa o modelin
   bugünkü hakkı bitmiştir: ertesi gün deneyin, başka bir modele geçin ya da Groq'u kullanın.
   `limit: 0` yazıyorsa o modelin ücretsiz katmanda hakkı yoktur; başka model seçin.

### Seçenek B: Groq (ücretsiz, yedek)

1. https://console.groq.com/keys adresinde hesap açıp **Create API Key** deyin.
2. `.env`: `LLM_SAGLAYICI=groq` ve `GROQ_API_KEY=...`

Varsayılan model `llama-3.3-70b-versatile`. Çok hızlıdır; günlük token sınırı vardır.

### Seçenek C: Ollama (tamamen yerel, internet ve anahtar gerekmez)

1. https://ollama.com/download adresinden Ollama'yı kurun.
2. Araç çağırmayı destekleyen bir model indirin: `ollama pull qwen3:8b` (yaklaşık 5 GB, en az 8 GB RAM önerilir).
3. `.env`: `LLM_SAGLAYICI=ollama`

Yerel küçük modeller araç seçiminde bulut modellerinden daha sık hata yapar; sunum için Gemini daha güvenlidir.

### Seçenek D: Anthropic Claude (ücretli)

`.env`: `LLM_SAGLAYICI=anthropic`, ardından `ant auth login` (tarayıcıdan Claude Console girişi) ya da
`ANTHROPIC_API_KEY=...`. Varsayılan `claude-opus-5-5`; daha ucuzu için `LLM_MODEL=claude-haiku-5-5`.

Model değiştirmek için her sağlayıcıda `LLM_MODEL=...` satırı kullanılabilir.

## Çalıştırma

```bash
python main.py                    # etkileşimli: ihbar metnini yazın
python main.py --senaryo 3        # hazır senaryo (depo ve ekipler önce örnek verilere sıfırlanır)
python main.py --istek "Triyaj et: '...'"
python main.py --sifirla          # ihbar deposunu (10 örnek kayıt) ve ekipleri sıfırla
```

Sunucu bir ihbarın adresini çözemezse terminalde mor bir kutu içinde il/ilçe/mahalle sorulur
(MCP elicitation). Yazdığınız yanıt sunucuda doğrulanır; bilmiyorsanız İl alanını boş bırakıp
Enter'a basın, ihbar teyit kuyruğuna gider. `--senaryo 13` gibi senaryolarda önerilen yanıt hazır
gelir, Enter ile kabul edilir.

Demo için önerilen sıra: `--senaryo 3` (eksik adres, önceki ihbarla tamamlanır), `--senaryo 11`
(ekip dolu, başka ilçeden ekip), `--senaryo 13` (ajan kullanıcıya adresi sorar).

Ekranda sırayla şunlar görünür: MCP'den keşfedilen araçlar, plan, her turdaki araç çağrıları ve
argümanları, araç sonuçları (✓/✗), modelin düşünce özeti, nihai yanıt ve özet (tur, araçlar, hata, token).

Sunucuyu tek başına incelemek için: `fastmcp dev server/triyaj_server.py` (MCP Inspector).

Demo için hata simülasyonu: `python main.py --senaryo 8` (senaryo `koordinat_dogrula`'nın ilk çağrısını
bilerek başarısız yapar).

## Testler

```bash
pytest                            # 65 test, API anahtarı gerektirmez
python -m eval.calistir           # 13 senaryo, gerçek LLM ile → eval/sonuclar.md tablosu
python -m eval.calistir 4 7 9     # yalnızca seçili senaryolar (tabloya eklenir)
python -m eval.calistir --yeni    # önceki sonuçları silip baştan başla
python scripts/arac_degerlendir.py   # araçların NLP başarımı (LLM'siz)
```

* `tests/test_araclar.py`: adres çıkarma, maskeleme, aciliyet, doğrulama, eşleştirme birim testleri
* `tests/test_mcp.py`: MCP protokolü üzerinden keşif, çağrı, hata ve iş kuralı testleri; ekip atama
  (yerel, kapasite dolu, bekleme) ve kullanıcıya soru (elicitation: yanıt, yeniden sorma, ret)
* `tests/test_ajan.py`: gerçek MCP sunucusu + sahte LLM ile ajan döngüsü: dinamik karar, yeniden deneme,
  alternatif yol, ekip dolunca yeniden planlama, kullanıcıya soru, tamamlanma kontrolü, bilinmeyen araç, boş ihbar (geçersiz istek), azami tur sınırı
* `tests/test_llm_openai.py`: Gemini/Groq/Ollama katmanı: şema dönüşümü, sağlayıcı seçimi, mesaj biçimi
  (Gemini düşünce imzalarının korunması), JSON şeması desteklenmezse yedek plan yolu, 429 kota yönetimi
* `tests/test_eval.py`: değerlendirme betiği: LLM hata mesajının tabloya yazılması, kota hatasında durma,
  sonuçların birleştirilmesi

`eval/senaryolar.json` şartnamedeki tüm durumları kapsar: tek araç (1, 10), çoklu araç (2, 9), ara sonuca
göre yeni karar (3, 4, 5, 11, 12, 13), araç gerektirmeyen (6), geçersiz istek (7), başarısız araç çağrısı (8).
Kullanıcıya soru sorulan senaryolarda yanıt senaryodaki `kullanici_yaniti` alanından gelir (13); bu alan
yoksa kullanıcı yanıt vermemiş sayılır (4, 5).
`eval/calistir.py` her senaryo için beklenen araçları ve kuyruğu otomatik kontrol edip rapordaki
tabloyu (`Test | Kullanıcı İsteği | Çağrılan Araçlar | Sonuç`) üretir. Başta hangi modelin kullanıldığını
ve nereden seçildiğini yazar (`varsayılan` ya da `.env içindeki LLM_MODEL satırı`).

Ücretsiz kotaya uygun çalışır: kota (429) ya da anahtar (401) hatası gelirse kalan senaryolar için
boşuna istek atmaz, Google'ın gerçek hata mesajını gösterir ve devam komutunu yazar
(ör. `python -m eval.calistir 6 7 8 9 10`). Sonuçlar önceki `eval/sonuclar.json` ile birleştirilir;
dil modeli hatasıyla biten bir senaryo, önceki geçerli sonucun üzerine yazılmaz.

## Veri

* `data/gazetteer.json`: 11 deprem ili, tüm ilçeleri (124) ve yoğun ihbar gelen ilçelerden seçilmiş
  mahalleler. Koordinatlar ilçe merkezlerinin **yaklaşık** değerleridir. Tam bir mahalle listesi
  `data/mahalleler.csv` (`il,ilce,mahalle`) olarak eklenirse otomatik yüklenir.
* `data/onceki_ihbarlar.json`: eşleştirme demosu için 10 sentetik, anonim önceki ihbar.
* `data/ornek_ihbarlar.jsonl`: 30 sentetik etiketli ihbar. Sözlükle aynı kişi tarafından yazıldığı için
  yalnızca bir akıl sağlığı kontrolüdür; gerçek başarım için aşağıdaki veri kullanılmalıdır.
* Gerçek veri: Afet Harita ekibinin Hugging Face'te açık paylaştığı `deprem-private/intent_train_v13_anonymized`
  ve `intent_test_v13_anonymized` (isimler maskeli, çok etiketli). İndirmek ve modeli eğitmek için:

```bash
pip install datasets
python scripts/veri_indir.py                        # telefonları maskeleyerek data/hf_intent_*.jsonl yazar
python scripts/model_egit.py                        # data/kategori_modeli.joblib (hibrit sınıflandırıcı)
python scripts/arac_degerlendir.py data/hf_intent_test.jsonl
```

**Etik:** Gerçek tweet'lerde isim ve telefon bulunur. Sunucu her metni işlemeden ve saklamadan önce
telefon ve kullanıcı adlarını maskeler; nihai yanıtlarda kişisel veri tekrarlanmaz. Sunumda yalnızca
sentetik veya anonimleştirilmiş örnekler kullanılmalıdır.

## Sınırlılıklar

* Adres çıkarımı kural tabanlıdır; çok bozuk yazımlarda ya da adres anahtar kelimesi olmayan
  metinlerde ("kilisenin arkasındaki bina") başarısız olabilir.
* Mahalle sözlüğü bir alt kümedir; sözlükte olmayan mahalleler ilçe düzeyinde ("kismi") doğrulanır.
* Koordinatlar ilçe merkezidir, bina düzeyinde değildir.
* Kuyruklar ve ekip durumu JSON dosyalarında tutulur; gerçek kullanım için veritabanı gerekir.
* Ekip listesi (`data/ekipler.json`) kurgusaldır; mesafeler ilçe merkezleri arası kuş uçuşudur,
  tahmini varış süresi sabit ortalama hızla hesaplanır.
* Ajanın kararları dil modeline bağlıdır; aynı istek farklı çalıştırmalarda küçük farklarla sonuçlanabilir.
  Küçük yerel modeller (Ollama) araç seçiminde daha sık hata yapar.
* Ücretsiz API katmanlarının istek sınırları uzun test koşularını yavaşlatabilir.

## Klasör yapısı

```
main.py                 terminal arayüzü
agent/                  ajan döngüsü, LLM sağlayıcıları, MCP istemcisi, görev durumu
server/triyaj_server.py MCP sunucusu (araç tanımları ve iş kuralları)
server/nlp/             araçların NLP gerçekleştirimleri
data/                   gazetteer, örnek ihbarlar, kurgusal ekip listesi
eval/                   senaryolar ve otomatik değerlendirme
scripts/                veri indirme, model eğitimi, araç değerlendirme
tests/                  pytest testleri
```

## Ekip çalışması

```bash
git pull                          # en güncel kodu al
git checkout -b ozellik/adiniz    # kendi dalınızda çalışın
pytest                            # göndermeden önce testler geçmeli
git push -u origin ozellik/adiniz # sonra GitHub'da Pull Request açın
```

`.env` dosyanızı asla commit etmeyin; herkes kendi API anahtarını kendi `.env` dosyasında tutar.
