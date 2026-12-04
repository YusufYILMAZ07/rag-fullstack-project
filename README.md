# Offline Ders Notu — Kaynak Atıflı, Hibrit (Bulut + Yerel) RAG Asistanı

[![CI](https://github.com/YusufYILMAZ07/rag-fullstack-project/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/YusufYILMAZ07/rag-fullstack-project/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![Flutter stable](https://img.shields.io/badge/Flutter-stable-02569B?logo=flutter&logoColor=white)

> Öğrencilerin yüklediği PDF ders materyallerinden **kişiselleştirilmiş ders notu** üreten,
> PDF içeriğiyle **kaynak atıflı soru-cevap** yapan ve **internet bağlantısı olmadan da
> tam çalışan** bir bitirme projesi. Ücretsiz bir bulut modeli isteğe bağlı olarak
> devreye alınabilir; bağlantı yoksa veya bulut hata verirse sistem sessizce yerel
> Ollama modeline düşer.

**Durum:** Adım 4/4 tamamlandı — backend `/api` sözleşmesi (ders, belge, not, sohbet,
çalışma, **Feynman değerlendirmesi**, **çıkmış soru eşleştirici**, **akıllı
Edge–Cloud yönlendirici + telemetri**, **hibrit LLM ayarları**), Flutter + `drift`
tabanlı **offline-first** istemci (uygulama içi **AI motoru ayarları** + yanıtı üreten
motoru gösteren **canlı rozetler**, tıklanabilir **PDF sayfa kanıtı**) ve **RAG
benchmark paketi** (sentetik Türkçe korpus, getirim + uçtan uca yanıt/atıf ölçümü,
tez tabloları) hazır. Ölçüm raporu:
[`docs/benchmark_report.md`](docs/benchmark_report.md).

---

## 1. Neden bu mimari? (Eski prototipin hataları ve çözümleri)

| Eski prototip sorunu | Bu projedeki çözüm |
|---|---|
| İngilizce odaklı `all-MiniLM-L6-v2` embedding, internete bağımlı | Ollama üzerinden **`bge-m3`** (1024d, çok dilli, PyTorch yok) |
| Sabit 1000 karakterlik, örtüşmesiz kör bölme | `RecursiveCharacterTextSplitter` **chunk_size=900 / overlap=180**, Türkçe cümle ve formül sınırlarına saygılı, **sayfa bazlı** |
| 12.000 karakterlik sabit bağlam (uzun PDF'lerin çoğu atlanıyor) | **Map-Reduce** not üretimi: bölüm bazlı özet → hiyerarşik birleştirme; bağlam sınırı yok |
| Yalnızca `PyPDFLoader` (taranmış/tablolu PDF'lerde boş çıktı) | **PyMuPDF** sayfa/tablo farkındalıklı çıkarım + taranmış sayfalarda **yerel RapidOCR** fallback |
| Monolitik `main.py`, import'ta ağır model yükleme, async içinde senkron I/O | Katmanlı mimari; `lifespan` + **tembel** model yükleme; tüm CPU işleri `asyncio.to_thread`, Chroma çağrıları kilitli thread'de |
| Sürümsüz `requirements.txt`, hash kontrolü yok, silme/güncelleme ucu yok | **Tam sabitlenmiş** sürümler, **SHA-256** ile mükerrer engelleme, belge/ders silme uçları (Chroma + BM25 + PDF + SQLite temizliği) |
| Frontend'de RAG ekranı, streaming ve offline önbellek yok | SSE olay sözleşmesi (`meta`/`citations`/`token`/`done`) + Flutter `drift` (Adım 3) |

**Ek olarak:** hibrit getirim (vektör + BM25, Reciprocal Rank Fusion), kaynak atıflı yanıt
zorunluluğu, `[DosyaAdı.pdf, s. 12]` biçimli deterministik kaynak listesi, SM-2 aralıklı tekrar,
JSON doğrulamalı flashcard/quiz üretimi, **Feynman aktif öğrenme** (anlatımı puanlama,
eksik nokta + kavram yanılgısı tespiti, Sokratik takip sorusu), tıklanabilir **PDF sayfa
kanıtı** (alıntı sarı vurguyla), **çıkmış soru eşleştirici** (LLM'siz, %100 offline sınav
analizi) ve **akıllı Edge–Cloud yönlendirici** (kısa işler cihazda, uzun sentez bulutta).

---

## 2. Mimari

```
┌──────────────────────────── Flutter (Adım 3) ────────────────────────────────┐
│  macOS / mobil · SSE ile canlı yanıt · drift ile cihaz içi offline önbellek  │
│  AI motoru ayarları (auto | cloud | offline) · yanıt başına canlı motor rozeti│
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │ HTTP + SSE
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                        FastAPI backend (Adım 1–2 ✅)                         │
│  routers/  → courses · documents · notes · chat · study · settings/llm       │
│  services/ → PDF+OCR · ingest · not (map-reduce) · çalışma · LlmRouter       │
│  rag/      → chunking · embeddings · Chroma · BM25 · hybrid retriever · QA    │
│  db/       → SQLite (SQLAlchemy 2 async + aiosqlite), WAL, FK cascade         │
└──────┬───────────────────┬────────────────────────────┬─────────────────────┘
       │ auto/cloud        │ offline                    │ yerel disk
┌──────▼─────────────┐ ┌───▼────────────────────┐ ┌─────▼──────────────────────┐
│ Bulut sağlayıcı    │ │ Ollama (127.0.0.1:11434│ │  data/                     │
│ (isteğe bağlı;     │ │ · qwen2.5:3b (4096 ctx)│ │  · app.db (ders, belge…)   │
│  hata → Ollama)    │ │ · bge-m3 (1024d)       │ │  · chroma/ · bm25/         │
│ Gemini/Groq/OpenAI │ │                        │ │  · uploads/… · llm_settings│
└────────────────────┘ └────────────────────────┘ └────────────────────────────┘
```

### Getirim akışı (soru-cevap)

```
soru ──► bge-m3 embedding ──► Chroma (kosinüs, top-24) ─┐
   └───► BM25 (Türkçe tokenizer, top-24) ───────────────┴──► RRF (k=60) ──► bağlam bütçesi
                                                                            │
                            [Dosya.pdf, s. 12] atıfları ◄── sıkı sistem istemi + qwen2.5:3b
```

## 3. Klasör yapısı

```
offline-ders-notu/
├── README.md
├── setup_offline.sh                 # tek komutluk kurulum (venv + modeller + font)
├── start_local.sh                   # Ollama + backend'i tek komutta başlatır (Ctrl+C temiz kapatır)
├── DEMO_CHECKLIST.md                # jüri için 5 dakikalık çevrimdışı demo akışı
├── .gitignore
├── .github/
│   └── workflows/ci.yml             # CI: backend (ruff+pytest+mock benchmark) ∥ Flutter (analyze+test)
├── backend/
│   ├── requirements.txt             # TÜM sürümler sabit
│   ├── requirements-dev.txt         # + pytest, ruff
│   ├── pyproject.toml               # pytest asyncio_mode=auto, ruff kuralları
│   ├── .env.example
│   ├── app/
│   │   ├── main.py                  # lifespan, CORS, hata işleyicileri, /health
│   │   ├── deps.py                  # servis kayıt defteri (Depends için)
│   │   ├── core/                    # config, logging, errors, http, utils, enums, sse
│   │   ├── db/                      # base, types (UTC), models, session (WAL/FK)
│   │   ├── schemas/                 # course, document, note, chat, flashcard, feynman, health
│   │   ├── rag/                     # chunking, embeddings, vector_store, bm25,
│   │   │                            # retriever (RRF), prompts, qa
│   │   ├── services/                # pdf, ocr, text, ingest, llm, ollama,
│   │   │                            # note (map-reduce), study, srs, feynman, export, health
│   │   ├── routers/                 # health + courses/documents/notes/chat/study/feynman
│   │   └── assets/fonts/            # PDF export için DejaVuSans (setup indirir)
│   ├── scripts/
│   │   └── smoke_offline.py         # uçtan uca duman testi (PDF → RAG → export)
│   ├── benchmarks/                  # Adım 4: korpus + getirim/E2E/rapor CLI'ları
│   │   ├── dataset/                 # 3 sentetik PDF (15 sayfa) + 25 soruluk altın küme
│   │   ├── results/                 # retrieval.json, e2e.json (mock koşusu)
│   │   └── generate_report.py       # docs/benchmark_report.md + .tex (+ --charts → PNG)
│   └── tests/                       # 27 test dosyası (SSE dahil), 299 test (~10 sn)
├── frontend/                        # Flutter istemcisi (Adım 3 — hazır)
│   ├── lib/
│   │   ├── core/                    # config (API_BASE_URL + ayar), M3 tema, SSE, SM-2
│   │   ├── data/
│   │   │   ├── local/app_database.dart  # drift şeması: 8 tablo + kuyruk + sorgular
│   │   │   ├── remote/api_client.dart   # /health + tüm /api uçları, SSE akışları
│   │   │   ├── models.dart              # arayüz modelleri (ders, not, kart, atıf, Feynman, sınav, telemetri)
│   │   │   └── repositories/            # offline-first ders/belge/not/sohbet/çalışma/Feynman
│   │   ├── providers/               # Riverpod sağlayıcıları + senkron kontrolcüsü
│   │   ├── features/                # shell, courses, documents, notes, chat, study
│   │   └── main.dart
│   └── test/                        # SSE, offline kuyruk, API, sayfa kanıtı, sınav analizi, Feynman
├── docs/                            # tez çıktıları: benchmark raporu + LaTeX tablolar
└── data/                            # git dışı: app.db, chroma/, bm25/, uploads/
```

---

## 4. Kurulum (8 GB M1 MacBook Air, %100 offline çalışma)

```bash
# 1) Ollama'yı kurun ve çalıştırın (yalnızca ilk kurulumda internet gerekir)
brew install --cask ollama        # veya https://ollama.com/download
open -a Ollama

# 2) Modelleri indirin (tek seferlik)
ollama pull bge-m3                # embedding: ~1.2 GB
ollama pull qwen2.5:3b            # LLM: ~1.9 GB (8 GB RAM için)

# 3) Projeyi kurun
cd offline-ders-notu
chmod +x setup_offline.sh && ./setup_offline.sh

# 4) Sunucuyu ve Ollama'yı tek komutla başlatın
./start_local.sh                  # /health kontrolü + Ctrl+C ile temiz kapanış

# 5) Doğrulayın (script zaten özet yazar)
curl -s http://127.0.0.1:8000/health | python3 -m json.tool
```

`start_local.sh`, 8 GB M1 Air için `OLLAMA_MAX_LOADED_MODELS=1` ve
`OLLAMA_KEEP_ALIVE=2m` ayarlarını verir, Ollama'yı (çalışmıyorsa) arka planda
başlatır, FastAPI'yi `127.0.0.1:8000` üzerinde açar, `/health` yanıtını özetler
ve `Ctrl+C` ile iki süreci birlikte kapatır. Codespaces/LAN için
`APP_HOST=0.0.0.0 ./start_local.sh`.

### Jüri demosu

Wi-Fi kapalıyken uçtan uca 5 dakikalık akış (PDF → SSE → Cornell notu + PDF
export → kaynak atıflı soru → tuzak soru → offline flashcard/quiz → SM-2
senkronu) ve yedek planlar: [`DEMO_CHECKLIST.md`](DEMO_CHECKLIST.md).

Kurulumdan sonra **internet bağlantısı kapatılabilir**; `APP_LLM_MODE=offline`
(veya bulut anahtarı tanımlı değilken) uygulama yalnızca `127.0.0.1:11434`
(Ollama) ve yerel disk ile konuşur (`trust_env=False`, dış istek yok). Hibrit
modda bulut isteğe bağlıdır: yapılandırılmazsa hiç denenmez, hata verirse aynı
istek otomatik olarak Ollama'ya düşer (bkz. [Hibrit LLM](#hibrit-llm-ücretsiz-bulut--otomatik-offline-fallback)).

### Model seçimi

| Cihaz | `APP_LLM_MODEL` | `APP_LLM_NUM_CTX` | Not |
|---|---|---|---|
| 8 GB RAM (M1 Air) | `qwen2.5:3b` | `4096` | Varsayılan; en iyi hız/başarı dengesi |
| 16 GB+ RAM | `qwen2.5:7b` | `8192` | Daha tutarlı uzun notlar, ~2× yavaş |

> 8 GB cihazda `num_ctx` değerini 4096'nın üzerine çıkarmak bellek baskısı yaratır;
> uzun PDF'ler zaten Map-Reduce ile parça parça işlendiği için gerek yoktur.

### Hibrit LLM (ücretsiz bulut + otomatik offline fallback)

Sohbet, not üretimi ve quiz/flashcard çağrıları tek bir `LlmRouter` üzerinden
gider; hangi arka ucun kullanıldığını `APP_LLM_MODE` belirler:

| Mod | Davranış |
|---|---|
| `smart` | **Akıllı Edge–Cloud**: istek karmaşıklığına göre yönlendirir. Kısa soru-cevap (giriş < `APP_SMART_LOCAL_MAX_CHARS`, varsayılan 3.500 karakter) internet olsa bile **yerel Ollama**'da kalır (sıfır maliyet, veri cihazdan çıkmaz). Uzun not / Feynman / quiz / çoklu PDF sentezi bulut anahtarı varsa **buluta** gider; bulut hata verirse aynı istek yerele düşer. `RouteInfo.policy` ("smart: kısa istek → yerel") gerekçeyi taşır. |
| `auto` (varsayılan) | Bulut yapılandırılmışsa (sağlayıcı + anahtar) bulut kullanılır; ağ hatası, kota (429), 5xx veya zaman aşımında **aynı istek** Ollama'ya düşer (`fallback_used=true`, `fallback_reason` dolu). Anahtar yoksa hiç bulut denenmez. |
| `cloud` | Yalnızca bulut; anahtar yoksa istek **503** ile anlaşılır hata döner. Sessiz fallback yoktur (değerlendirme sırasında hangi modelin yanıtladığı belirsizleşmesin). |
| `offline` | Yalnızca Ollama; dış ağa hiç çıkılmaz (`trust_env=False`). Wi-Fi kapalı jüri demosu için bunu seçin. |

Her çağrı `RouteTelemetry` sayacına işlenir (`local_calls`, `cloud_calls`,
`fallback_calls`, `local_ratio_pct`, `avg_local_ms`, `avg_cloud_ms`). Sayaçlar
`GET /api/settings/telemetry` ve `/health` yanıtındaki `telemetry` alanından
okunur; arayüzdeki **Sistem Durumu** kartı "Yerel %X · Bulut %Y" özetini gösterir.

Anahtar ve mod **çalışma zamanında** `/api/settings/llm` üzerinden değiştirilebilir;
sunucu yeniden başlatılmaz (tek `Settings` örneği güncellenir):

```bash
curl -X PUT http://127.0.0.1:8000/api/settings/llm \
  -H 'Content-Type: application/json' \
  -d '{"llm_mode":"auto","cloud_provider":"groq","cloud_api_key":"gsk_...","cloud_model":"llama-3.3-70b-versatile"}'
curl http://127.0.0.1:8000/api/settings/llm/route    # son isteğin gerçek rotası
curl -X POST http://127.0.0.1:8000/api/settings/llm/test  # anahtarı doğrular, model listesini döner
```

* API anahtarı **hiçbir zaman** yanıt/günlükte görünmez; yalnızca
  `cloud_api_key_masked` (ör. `gsk_…4f2a`) döner. `cloud_api_key` boş gönderilirse
  mevcut anahtar korunur.
* Arayüzden girilen ayarlar `data/llm_settings.json` dosyasına atomik ve `0o600`
  izinlerle yazılır. Açılışta `.env`/ortam değişkenleri dosyadaki değerleri ezer;
  arayüzden yapılan `PUT` ise son sözü söyler ve ortamla sabitlenmiş alanları
  `env_locked` listesinde raporlar. `DELETE /api/settings/llm` dosyayı silip
  yeniden ortam değişkenleri/varsayılanlara döner.
* Her yanıt rotayı taşır (`engine`, `provider`, `model`, `fallback_used`,
  `fallback_reason`); SSE akışında `meta` olayı `llm_mode`+`cloud`, `done`
  olayı ise aynı alanları içerir. Böylece "hangi model yanıtladı" sorusu
  yanıt gövdesinden kanıtlanabilir.

### Önemli ortam değişkenleri (`.env`)

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `APP_DATA_DIR` | `./data` | SQLite + Chroma + BM25 + PDF'ler |
| `APP_LLM_MODEL` | `qwen2.5:3b` | Yerel sohbet modeli |
| `APP_LLM_MODE` | `auto` | `smart` \| `auto` \| `cloud` \| `offline` (bkz. hibrit LLM) |
| `APP_SMART_LOCAL_MAX_CHARS` | `3500` | `smart` modda yerelde kalan isteklerin en büyük giriş uzunluğu |
| `APP_OFFLINE_NOTE_MAX_MAP_UNITS` | `12` | Çevrimdışı not üretiminde güvenlik valfi: dev kitapta en fazla bu kadar bölüm özetlenir |
| `APP_CLOUD_PROVIDER` | `gemini` | `gemini` \| `groq` \| `openai` \| `custom` |
| `APP_CLOUD_API_KEY` | — | Bulut anahtarı (maskelenir, günlüğe yazılmaz) |
| `APP_CLOUD_MODEL` | — | Boşsa sağlayıcı varsayılanı uygulanır |
| `APP_CLOUD_BASE_URL` | — | `custom` sağlayıcı için zorunlu OpenAI uyumlu adres |
| `APP_EMBEDDING_MODEL` | `bge-m3` | Yerel embedding modeli |
| `APP_OCR_ENABLED` | `true` | Taranmış sayfalarda OCR fallback |
| `APP_OCR_MIN_PAGE_CHARS` | `60` | Bu eşiğin altındaki sayfa taranmış sayılır |
| `APP_CHUNK_SIZE` / `APP_CHUNK_OVERLAP` | `900` / `180` | Metin parçalama |
| `APP_RETRIEVAL_TOP_K` | `6` | Bağlama giren parça sayısı |
| `APP_RRF_K` | `60` | Hibrit füzyon sabiti |
| `APP_NOTE_MAP_INPUT_CHARS` | `3200` | Map aşaması bölüm boyutu |
| `APP_NOTE_MAX_MAP_UNITS` | `80` | Çok uzun belgelerde üst sınır |
| `APP_EXPORT_FONT_PATH` | — | PDF için Unicode TTF (otomatik aranır) |

## 5. API sözleşmesi

### Çekirdek uçlar (Adım 1)

| Yöntem | Yol | Açıklama |
|---|---|---|
| `GET` | `/` | Uygulama bilgisi ve aşama |
| `GET` | `/health` | SQLite · Chroma · Ollama · LLM · `bge-m3` · OCR · disk durumu |
| `GET` | `/health/live` | Süreç ayakta mı (liveness) |
| `GET` | `/docs` | Otomatik OpenAPI arayüzü |

`/health` örnek yanıt (kısaltılmış):

```json
{
  "status": "ok",
  "app": "Offline Ders Notu",
  "version": "0.1.0",
  "offline_only": true,
  "models": {"llm": "qwen2.5:3b", "embedding": "bge-m3", "embedding_dim": 1024, "num_ctx": 4096},
  "components": [
    {"name": "sqlite", "state": "ok", "detail": "2 ders, 5 belge"},
    {"name": "chromadb", "state": "ok", "detail": "412 parça indeksli"},
    {"name": "ollama", "state": "ok", "detail": "Ollama çalışıyor (3 model)"},
    {"name": "llm", "state": "ok", "detail": "qwen2.5:3b hazır"},
    {"name": "embedding", "state": "ok", "detail": "bge-m3 hazır"},
    {"name": "ocr", "state": "ok", "detail": "rapidocr-onnxruntime kurulu"},
    {"name": "disk", "state": "degraded", "detail": "1.8 GB boş / 228.0 GB"}
  ]
}
```

### `/api` uçları (Adım 2 — hazır)

| Yöntem | Yol | Kullandığı servis / not |
|---|---|---|
| `GET/POST` | `/api/courses` | SQLAlchemy modelleri (belge/not/parça sayılarıyla) |
| `GET/PATCH/DELETE` | `/api/courses/{id}` | `IngestService.purge_course` (vektör + BM25 + PDF + SQLite); `PATCH` `description: null` ile alanı temizler |
| `GET/POST` | `/api/courses/{id}/documents` | `IngestService.ingest` (çoklu PDF, SHA-256 hash kontrolü, 202 + arka plan) |
| `GET/DELETE` | `/api/documents/{id}` | `DocumentRead` + `IngestService.delete_document` |
| `GET` | `/api/documents/{id}/status` | İndeksleme ilerlemesi (**SSE**, `event: progress`) |
| `POST` | `/api/notes` | `NoteService.generate` + `Note` kaydı (`save=false` ile kaydetmez) |
| `POST` | `/api/notes/stream` | Aynı üretim (**SSE**: `stage` → `token` → `done`) |
| `GET` | `/api/notes?course_id=` | Not özetleri (yeni → eski) |
| `GET/DELETE` | `/api/notes/{id}` | Tek not / silme |
| `GET` | `/api/notes/{id}/export?format=md\|pdf` | `ExportService.to_markdown/to_pdf`, `Content-Disposition: attachment` |
| `POST` | `/api/chat/ask` | `QaService.answer` (atıflı yanıt; `stream=true` ise SSE döner) |
| `POST` | `/api/chat/ask/stream` | `QaService.stream_answer` → **SSE** |
| `GET/DELETE` | `/api/courses/{id}/chat/history` | Oturum bazlı sohbet geçmişi / temizleme |
| `POST` | `/api/study/generate` | `StudyService.generate` (not veya ders içeriğinden kart + quiz) |
| `GET` | `/api/study/due?course_id=` | Zamanı gelen kartlar (SM-2) |
| `GET` | `/api/courses/{id}/flashcards` | Dersin tüm kartları |
| `GET` | `/api/courses/{id}/quiz?limit=` | SQLite'a kaydedilmiş quiz soruları (yeni → eski, `limit` 1–100) |
| `POST` | `/api/flashcards/{id}/review` | `srs.review` (SM-2 kalite 0–5) |
| `POST` | `/api/courses/{id}/feynman/evaluate` | `FeynmanService.evaluate`: anlatımı ders materyaline göre puanlar (0–100 + `mastery`), eksik nokta/kavram yanılgısı çıkarır, `201` + kayıt |
| `GET` | `/api/courses/{id}/feynman/history?limit=` | Dersin değerlendirmeleri (yeni → eski, `limit` 1–100) |
| `DELETE` | `/api/feynman/{id}` | Kaydı siler (`204`; yoksa `404`) |
| `POST` | `/api/courses/{id}/exam-analyze` | `ExamService.analyze`: çıkmış sınav PDF'i (`file`) **veya** `questions_text` alır; soruları regex ile ayırır (≤40), hibrit getirimle sayfalara eşleştirir → `question_matches`, `hotspots` (ağırlık %), `uncovered_questions`. **LLM çağrısı yok**; `multipart/form-data` |
| `GET/PUT/DELETE` | `/api/settings/llm` | Hibrit LLM ayarları (anahtar maskeli; `PUT` anında etkin, `DELETE` `.env`'e döner) |
| `GET` | `/api/settings/llm/route` | Son isteğin gerçek rotası (`engine`, `provider`, `model`, `fallback_used`, `fallback_reason`, `policy`) |
| `GET` | `/api/settings/telemetry` | Edge–Cloud sayaçları: `local_calls`, `cloud_calls`, `fallback_calls`, `local_ratio_pct`, `avg_local_ms`, `avg_cloud_ms`, `last_policy` |
| `POST` | `/api/settings/llm/test` | Bulut anahtarını doğrular, erişilebilen modelleri listeler (anahtar sızdırmaz) |

> PDF yükleme `202 Accepted` döner; dosya 1 MB'lık parçalarla okunur ve
> `APP_PDF_MAX_MB` aşılırsa istek **413** ile kesilir. İndeksleme arka planda
> sürer, ilerleme SSE ile bildirilir.

### SSE olay sözleşmesi (uygulandı)

Tüm akış uçları aynı çerçeveyi kullanır (`backend/app/core/sse.py`): her olay
`event: <ad>` + tek satır JSON `data:` ve ardından boş satır; 15 sn veri
gelmezse `: ping` keep-alive satırı gönderilir.

```
event: meta
data: {"model":"qwen2.5:3b","retrieved_chunks":6,"session_id":"a1b2…"}

event: citations
data: {"citations":[{"label":"[Ders.pdf, s. 12]","file_name":"Ders.pdf","page_number":12}]}

event: token
data: {"text":"Türev, "}

event: token
data: {"text":"fonksiyonun ..."}

event: done
data: {"latency_ms":4210,"model":"qwen2.5:3b","session_id":"a1b2…","grounded":true}
```

Hata durumunda `event: error` + `{"message":"..."}` gönderilir; istemci akışı
kapatmadan kullanıcıya gösterir. Not üretimi akışında ek olarak
`event: stage` + `{"stage":"mapping"|"reducing",...}` olayları yayınlanır.

---

## 6. Tasarım kararları ve gerekçeleri

**Sayfa bazlı parçalama.** Parçalar sayfa içinde üretilir; böylece her parça tek bir
`page_number` taşır ve `[Ders.pdf, s. 12]` atıfları hiçbir zaman yanlış sayfayı göstermez.
Uzun sayfalar 180 karakter örtüşmeyle bölünür, böylece cümle/formül kopmaları önlenir.

**Hibrit getirim (RRF).** Yoğun vektör araması anlamı yakalar; BM25 ise nadir terimleri
(formül sembolleri, özel isimler) kaçırmaz. `skor = Σ 1/(60 + sıra)` ile iki farklı skor
ölçeği normalize edilmeden birleştirilir.

**Map-Reduce not üretimi.** 3.200 karakterlik bölümler ayrı ayrı özetlenir (her özet sayfa
referansı taşır), sonra hiyerarşik olarak birleştirilir. Böylece 300 sayfalık bir PDF bile
bağlam penceresine sığdırılmak zorunda kalmaz. Bölüm sayısı `APP_NOTE_MAX_MAP_UNITS`
değerini aşarsa bölümler eşit biçimde birleştirilir (uyarı rapora yazılır).

**Uydurma engeli.** QA sistem istemi yalnızca bağlamı kullanmayı, her iddiaya kaynak
göstermeyi ve bilgi yoksa sabit cümleyi ("Bu bilgi yüklediğin materyallerde bulunamadı.")
yazmayı zorunlu kılar. Uygulama ayrıca `grounded` bayrağı döndürür.

**Offline garantisi.** Chroma koleksiyonu `embedding_function=None` ile açılır; böylece
Chroma'nın varsayılan ONNX modelini indirme girişimi olmaz. HTTP istemcisi
`trust_env=False` ile sistem proxy'lerini yok sayar. Tüm modeller Ollama sürecinde durur.

**Bellek disiplini.** Tek eşzamanlı LLM isteği (semafor=1), 16'lık embedding batch'i,
`llm_keep_alive=2m` ve `embed_keep_alive=30s` — modeller iş bitince hızla bellekten
bırakılır. OCR varsayılan olarak 150 DPI ve ilk 40 sayfayla sınırlıdır; PDF başına üst
sınır 50 MB'tır. 8 GB cihazda takas baskısı oluşmaz.

## 7. Flutter istemcisi (Adım 3 — tamamlandı)

`frontend/` altındaki istemci **offline-first** çalışır: her okuma önce `drift`
(SQLite) yerel tablosundan anında gelir; backend erişilebilirse arka planda
`/api` çağrılarıyla güncellenir. Sunucu kapalıyken uygulama çökmez, üstte
"Çevrimdışı Mod — Yerel Önbellek Aktif" durum çubuğu görünür.

| Katman | Dosya | Görev |
|---|---|---|
| Ayar | `core/config/app_config.dart` | `--dart-define=API_BASE_URL`; varsayılan Android emülatörü `10.0.2.2:8000`, macOS/iOS/masaüstü `127.0.0.1:8000`; adres `SharedPreferences`'tan değiştirilebilir |
| Tema | `core/theme/app_theme.dart` | Material 3 aydınlık + karanlık tema; seçim kalıcı (`ThemeMode.system` dahil) |
| SSE | `core/network/sse_client.dart` | `event:`/`data:` satırlarını, çok satırlı veriyi, parçalı gelen UTF-8'i ve `: ping` heartbeat'ini ayrıştırır; abonelik iptalinde bağlantıyı kapatır |
| Yerel DB | `data/local/app_database.dart` | 8 tablo: ders, belge, not, sohbet, flashcard, quiz, Feynman geçmişi + `PendingReviews` kuyruğu; ders sayaçları tek sorguda |
| API | `data/remote/api_client.dart` | `/health`, `/health/live`, tüm `/api` uçları ve `GET/PUT/DELETE /api/settings/llm` + `POST …/test`; SSE açan akış metotları; RFC 5987 dosya adı çözümü |
| Depo | `data/repositories/` | Ders/belge/not/sohbet/çalışma için offline-first okuma + upsert; çevrimdışıyken Markdown'ı yerelden üretme |
| Durum | `providers/` | Riverpod sağlayıcıları; `SyncController` 20 sn'de bir `/health/live` yoklar, çevrimiçi olunca kuyruğu boşaltır |

**Çevrimdışı SM-2 kuyruğu.** Kart puanı önce `drift` üzerinde SM-2 ile uygulanır
(aralık/kolaylık/tekrar sayısı güncellenir) ve `PendingReviews` tablosuna yazılır.
`GET /health/live` başarılı olduğunda `SyncController` kuyruğu sırayla
`POST /api/flashcards/{id}/review` ucuna gönderir, sunucunun döndürdüğü takvimi
yerel karta yazar ve satırı kuyruktan siler. Kart silinmişse (404) satır düşürülür.

**Ekranlar.** `NavigationRail` (≥900 px) / `NavigationBar` (mobil) kabuğu altında
beş modül: Derslerim + sistem sağlığı, PDF belgeleri + canlı indeksleme,
Map-Reduce notları + md/pdf dışa aktarma, atıflı RAG sohbeti, çalışma
(flashcard + quiz + Feynman + sınav analizi). Eski prototipin `/api/v1/upload-pdf`,
`/api/v1/courses`, `/api/v1/study-notes` çağrıları tamamen kaldırıldı; istemci
yalnızca yeni `/api` sözleşmesini kullanır.

**Tıklanabilir PDF kanıtı.** Sohbet atıfları, Feynman kanıtları ve sınav analizi
eşleşmeleri `CitationCard` / eşleşme satırı olarak gösterilir; dokununca
`PdfPagePreviewDialog` açılır ve sayfa görüntüsü sunucudan PNG olarak gelir
(`GET /api/documents/{id}/pages/{n}/preview?q=...`). Alıntının ilk anlamlı 4–8
kelimesi sayfada sarı yarı-saydam vurguyla işaretlenir; görüntü yakınlaştırılabilir
ve sayfalar arasında gezinilebilir. Böylece "hangi sayfadan üretildi" sorusu ekran
görüntüsüyle kanıtlanır.

**Çıkmış soru eşleştirici (Sınav Analizi sekmesi).** Çıkmış sınav PDF'i yüklenir
veya sorular yapıştırılır; sunucu soruları regex ile ayırır ve **mevcut hibrit
getirimle** ders PDF'lerine eşleştirir. **Hiçbir LLM çağrısı yapılmaz**, bu yüzden
40 soruluk bir sınav saniyeler içinde analiz edilir. Arayüz üç bölüm gösterir:

* **Sınavda En Çok Çıkan Sayfalar (Sıcak Noktalar)** — ağırlık çubukları
  (`weight_pct`), tıklanınca sayfa kanıtı açılır.
* **Soru Eşleşmeleri** — her soru için en iyi 3 sayfa + kapsama rozeti
  (Güçlü/Kısmi/Zayıf).
* **Slaytlarda Karşılığı Zayıf Sorular** — materyalde karşılığı bulunmayan sorular;
  çalışma boşluklarını gösterir.

**Feynman aktif öğrenme sekmesi.** Çalışma ekranının üçüncü sekmesi, öğrencinin
konuyu kendi cümleleriyle anlatıp puan aldığı akıştır:
`POST /api/courses/{id}/feynman/evaluate` → puan göstergesi (0–100), ustalık
rozeti (`Başlangıç` · `Gelişiyor` · `İyi` · `Ustalaştı`; geçme eşiği 65), eksik
noktalar, kavram yanılgısı kartları (şiddet: Düşük/Orta/Yüksek + doğrusu), Sokratik
takip sorusu ve `CitationCard` kanıtları. Puanlama **yalnızca sunucuda** yapılır (ders
materyalinden getirim gerekir); geçmiş ise `LocalFeynmanSessions` tablosunda
önbelleklenir, listeden açılır ve silinebilir. `FeynmanRepository.refresh`
sunucu geçmişini upsert edip dönen kimlikler dışındaki satırları budar (başka
cihazda silinen kayıtlar düşer); silmede API `404` dönse bile yerel satır
temizlenir. Çevrimdışıyken değerlendirme düğmesi yerine açıklayıcı uyarı
gösterilir, geçmiş çevrimdışı okunur.

### AI motoru ayarları (uygulama içinden, yeniden başlatmadan)

Derslerim ekranındaki **Ayarlar** diyalogu iki bölümden oluşur: sunucu adresi ve
**AI Motoru**. İkinci bölüm `/api/settings/llm` uçlarını kullanır; kaydetme anında
etkindir ve sayfa yenilenince sistem sağlığı kartı yeni modu gösterir.

| Mod | Arayüzdeki karşılığı | Beklenen davranış |
|---|---|---|
| `smart` | **Akıllı (Edge–Cloud)** | Kısa soru-cevap cihazda kalır (sıfır maliyet, veri dışarı çıkmaz); uzun not/Feynman/quiz sentezi bulut anahtarı varsa buluta gider, bulut hata verirse otomatik yerele düşer. Sistem Durumu kartı "Yerel %X · Bulut %Y" özetini gösterir. |
| `auto` | **Hibrit (varsayılan)** | Bulut sağlayıcı + anahtar varsa önce bulut denenir; ağ hatası/kota (429)/5xx/zaman aşımında aynı istek Ollama'ya düşer ve arayüzde `fallback` rozeti + gerekçe görünür. Anahtar yoksa bulut hiç denenmez. |
| `cloud` | **Yalnızca bulut** | Tüm üretim bulut sağlayıcısından; anahtar yoksa istek anlaşılır bir `503` hatası döndürür (sessiz fallback yok). |
| `offline` | **Yalnızca yerel** | Tüm üretim Ollama'da; dış ağa çıkılmaz, veri cihazdan ayrılmaz. Jüri demosu için önerilen mod. |

* Sağlayıcı seçenekleri (`gemini`, `groq`, `openai`, `custom`) sunucudan gelir; `custom`
  seçilirse OpenAI uyumlu **Base URL** zorunludur.
* **API anahtarı yalnızca yazılabilir**: alan her açılışta boş gelir, sunucu yalnızca
  `cloud_api_key_masked` döndürür, kaydetme sırasında boş bırakılırsa mevcut anahtar korunur.
* **Bağlantıyı test et** düğmesi formu önce kaydeder, sonra `POST /api/settings/llm/test`
  ile sağlayıcının model listesini doğrular; hata mesajı anahtarı içermez.
* **Sıfırla** (`DELETE`) dosyadaki ayarları silip `.env`/varsayılanlara döner.
* Ortam değişkeniyle sabitlenmiş alanlar `env_locked` listesinde döner ve arayüzde
  kilitli olarak işaretlenir.

### Canlı motor rozetleri

Her yanıtın hangi arka uçtan geldiği **kanıtlanabilir** biçimde gösterilir:

| Yer | Rozet / gösterge | Kaynak |
|---|---|---|
| Sağlık kartı | `Bulut · groq` / `Yerel · qwen2.5:3b` + mod etiketi; son çağrı yedeğe düştüyse `fallback` | `/health` → `components[llm].extra` (`engine`, `provider`, `model`, `fallback_used`) |
| Sohbet yanıtı | Akış sırasında `meta`, tamamlanınca `done` olayından motor + sağlayıcı + model | SSE `meta` / `done` (`engine`, `provider`, `model`, `fallback_used`) |
| Not üretimi diyalogu | İlerleme çubuğunun yanında motor rozeti; fallback olduysa gerekçe kutusu | SSE `done` olayı |
| Fallback bildirimi | "Bulut yanıt vermedi; yerel modele geçildi (gerekçe)" | `EngineFallbackNotice` |

Rozet mantığı `features/common/widgets/engine_badge.dart` içinde tek yerde toplanmıştır;
`fallback` durumunda uyarı rengiyle çizilir. Böylece "hangi model yanıtladı" sorusu
ekran görüntüsüyle ve yanıt gövdesiyle aynı anda yanıtlanabilir.

```bash
cd frontend
flutter pub get
dart run build_runner build --delete-conflicting-outputs   # drift kodu üretir
flutter analyze && flutter test
flutter run -d macos                                        # M1 Air (masaüstü)
```

> `app_database.g.dart` depoda tutulur; `flutter pub get` sonrası kod üretimi
> yalnızca şema değiştiğinde gerekir.

## 8. Yol haritası: Adım 2–4 (tamamlandı)

**Adım 1 (tamamlandı).** PDF/OCR metin çıkarımı, sayfa bazlı parçalama, bge-m3 embedding,
ChromaDB + BM25 hibrit getirimi, Map-Reduce not üretimi, dışa aktarma, `/health` uç noktası,
ilk otomatik testler ve uçtan uca duman testi (`scripts/smoke_offline.py`).

**Adım 2 (tamamlandı).** `create_app()` altına `settings.api_prefix` (`/api`) ile
şu router'lar bağlanır:

| Router | Uç noktalar | Not |
|---|---|---|
| `courses` | `GET/POST /courses`, `GET/PATCH/DELETE /courses/{id}` | Ders bazlı izolasyon; silme üç katmanı temizler | ✅ |
| `documents` | `GET/POST /courses/{id}/documents`, `GET/DELETE /documents/{id}`, `GET /documents/{id}/status` | SHA-256 mükerrer denetimi, parçalı okuma + 413, SSE ilerleme | ✅ |
| `notes` | `POST /notes`, `POST /notes/stream`, `GET /notes`, `GET/DELETE /notes/{id}`, `GET /notes/{id}/export` | Map-Reduce üretim, SSE aşamaları, md/pdf indirme | ✅ |
| `chat` | `POST /chat/ask`, `POST /chat/ask/stream`, `GET/DELETE /courses/{id}/chat/history` | Atıflı yanıt + SQLite geçmiş | ✅ |
| `study` | `POST /study/generate`, `GET /study/due`, `GET /courses/{id}/flashcards`, `GET /courses/{id}/quiz`, `POST /flashcards/{id}/review` | JSON temizleme + 1 retry, SM-2 takvimi | ✅ |
| `feynman` | `POST /courses/{id}/feynman/evaluate`, `GET /courses/{id}/feynman/history`, `DELETE /feynman/{id}` | Kavram yanılgısı tespiti, JSON temizleme + 1 retry, geçmiş kaydı | ✅ |
| `exam` | `POST /courses/{id}/exam-analyze` | Çıkmış sınav PDF'i veya metni → soru eşleşmeleri, sıcak sayfalar, kapsanmayan sorular; **LLM'siz** (%100 offline) | ✅ |

**Geriye dönük uyumluluk yok.** Eski prototipin `/api/v1/...` yolları için uyumluluk
katmanı eklenmedi; Flutter istemcisi Adım 3'te doğrudan yeni `/api` sözleşmesine
taşınacak, böylece iki ayrı sözleşme bakım yükü oluşmaz.

**Adım 3 (tamamlandı).** `frontend/` altında Flutter + `drift` istemcisi:

| Modül | Ne yapar |
|---|---|
| Derslerim | `/health` özeti (Ollama, `qwen2.5:3b`, `bge-m3`, ChromaDB, OCR, online/offline, **etkin motor rozeti**), ders kartları + belge/not/tekrar sayıları, oluşturma/düzenleme/onaylı silme, tema, sunucu adresi ve **AI motoru ayarları** |
| Belgeler | Çoklu PDF yükleme (`file_picker`), 409 SHA-256 mükerrer uyarısı, `/documents/{id}/status` SSE ile canlı ilerleme (yüzde + aşama + sunucu mesajı), terminal olayda sunucu verisini yeniden çekme, hata + **Tekrar dene**, belge silme |
| Notlar | Cornell / sınav özeti / detaylı format + odak seçimi, `/notes/stream` SSE aşamaları ve canlı Markdown önizlemesi, motor rozeti + fallback bildirimi, **opsiyonel sayfa aralığı** (dev kitaplarda zaman aşımını önler), offline okuma, md/pdf dışa aktarma |
| Sohbet | `/chat/ask/stream` ile kelime kelime yanıt, genişletilebilir atıf kartları (`[Dosya.pdf, s. X]` + alıntı), yanıtı üreten motoru gösteren canlı rozet, yerel geçmiş ve temizleme |
| Çalışma | `/study/generate` + `GET /courses/{id}/quiz`, dönen flashcard + 4 SM-2 puanı, 4 şıklı quiz, anında vurgu/açıklama ve skor özeti; **Feynman** sekmesinde anlatım puanlama, eksik nokta/kavram yanılgısı kartları, Sokratik takip sorusu ve yerel geçmiş; **Sınav Analizi** sekmesinde çıkmış soru eşleştirme, sıcak sayfa ağırlıkları ve tıklanabilir sayfa kanıtı |

`drift` şeması 8 tablo + `PendingReviews` kuyruğu içerir; çevrimdışı çözülen
puanlar bağlantı gelince otomatik gönderilir. SSE istemcisi `event:`/`data:`
çerçevesini, `: ping` heartbeat'ini ve parçalı UTF-8'i yönetir. Testler:
`sse_client_test.dart` (ayrıştırma/iptal/hata), `offline_sync_test.dart`
(bellek içi drift + kuyruk senkronu), `api_client_test.dart` (mock HTTP),
`llm_settings_test.dart` (ayar/model ayrıştırma, anahtar sızdırmama, `POST /test`),
`engine_badge_test.dart` (motor/fallback rozetleri), `document_tile_test.dart`
(canlı ilerleme, terminal olayda tek yenileme, hata + tekrar dene),
`pdf_page_preview_test.dart` (vurgulu sayfa kanıtı, sayfa gezinme, çevrimdışı uyarı),
`exam_analyzer_test.dart` (sınav analizi modeli, multipart istek, sıcak nokta
çubukları, eşleşmeden PDF kanıtı açma) ve `feynman_test.dart` (JSON/rozet eşlemesi,
önbellek + budama, 404 toleranslı silme, sonuç/geçmiş arayüzü ve çevrimdışı engel).

**Adım 4 (tamamlandı).** `backend/benchmarks/` altında **tamamen çevrimdışı** ve
deterministik ölçüm paketi:

| Bileşen | Ne ölçer | Dosya |
|---|---|---|
| Korpus + altın küme | 3 sentetik Türkçe akademik PDF (15 sayfa), 25 soru (20 yanıtlanabilir + 5 bağlam dışı) | `dataset/corpus.py` |
| Getirim | vektör / BM25 / hibrit RRF × 3 parçalama ayarı; Recall@1/3/5, MRR, nDCG@5, gecikme, indeks süresi, tepe RSS | `benchmark_retrieval.py` |
| Uçtan uca | SSE akışı, atıf normalizasyonu; atıf doğruluğu/kesinliği/geri çağırması, anahtar kelime kapsamı, yanlış ret, uydurma oranı, ilk token/toplam gecikme | `benchmark_e2e.py` |
| Rapor | Markdown + `booktabs` LaTeX tabloları (en iyi hücre kalın); `--charts` ile matplotlib PNG grafikleri (`docs/charts/`) | `generate_report.py` |

`--mock` modu Ollama gerektirmez (deterministik hash embedding + kural tabanlı QA) ve
tekrarlanabilir sonuç üretir; `--live` aynı hattı bge-m3 + `qwen2.5:3b` ile çalıştırır.
Güncel mock sonuçları `docs/benchmark_report.md` içinde; başlıca bulgu, hibrit RRF'in
vektör aramasına yakın kalırken BM25'i tüm parçalama ayarlarında Recall@3'te geçmesi
(0.900'a karşı 0.850) ve 500/100 ayarının en iyi ortalama sıralamayı (MRR 0.900, nDCG@5
0.913) vermesidir. Bu sayılar **hattın doğruluğunu** ve rapor üretimini doğrular; mutlak
başarım iddiası için `--live` koşusu gerekir.

## 9. Test ve ölçüm planı

**Otomatik testler (backend 299 + Flutter 94 = 393 test).**

GitHub Actions hattı `.github/workflows/ci.yml` içinde tanımlıdır ve `main` dalına
her `push` ile her `pull_request` üzerinde **iki paralel iş** koşar; adımlar aşağıdaki
komutların aynısıdır (internet/Ollama gerekmez, benchmark `--mock` ile çalışır):

| İş | Adımlar |
|---|---|
| `backend` (Python 3.11) | `pip install -r requirements-dev.txt` → `bash -n setup_offline.sh start_local.sh` → `ruff check` → `pytest -k "not smoke"` → `python -m benchmarks.benchmark_retrieval --mock` |
| `frontend` (stable Flutter + SDK önbelleği) | `flutter pub get` → `flutter analyze` → `flutter test` |

Durum rozeti bu dosyanın en üstünde; ayrıntılı günlükler **Actions → CI** altındadır.

```bash
cd backend
.venv/bin/python -m pytest -q -k "not smoke"            # 299 birim + API testi (~10 sn)
.venv/bin/ruff check app tests scripts benchmarks        # lint kapısı
.venv/bin/python scripts/smoke_offline.py                # PDF → Chroma → getirim → export
APP_LLM_MODEL=llama3 .venv/bin/python scripts/smoke_offline.py --with-llm  # + yerel LLM

.venv/bin/python -m benchmarks.benchmark_retrieval --mock  # → benchmarks/results/retrieval.json
.venv/bin/python -m benchmarks.benchmark_e2e --mock        # → benchmarks/results/e2e.json
.venv/bin/python -m benchmarks.generate_report             # → docs/benchmark_report.md + .tex
.venv/bin/python -m benchmarks.generate_report --charts    # + docs/charts/*.png (matplotlib varsa)

cd ../frontend
flutter pub get
flutter analyze                                          # No issues found!
flutter test                                             # 94 test: SSE, offline kuyruk, API, LLM ayarları, rozetler, sayfa kanıtı, sınav analizi, Feynman
```

Kapsam: metin normalizasyonu, sayfa bazlı parçalama, Türkçe BM25 kök/stopword davranışı,
RRF füzyonu, LLM JSON çıktısının ayrıştırılması (kod bloğu, kirli çıktı), SM-2 aralıkları,
PDF çıkarımı ve OCR baypası, `ValidationAppError` eşlemesi, atıf normalizasyonu
(`[1]` → `[Dosya.pdf, s. N]`), SSE akışında bölünen atıf işaretlerinin tamponlanması,
`/health` sözleşmesi, Step 1 performans ayarları, ders/belge uçlarının silme ve mükerrer
denetimi, not üretiminin SSE aşamaları + md/pdf dışa aktarma, sohbet atıfları ve geçmişi,
SM-2 tekrar takvimi, çalışma seti üretiminde bozuk JSON retry davranışı ve
`GET /api/courses/{id}/quiz` okuma ucu (limit/404/boş liste), Feynman
değerlendirmesinde puan→ustalık eşlemesi, kavram yanılgısı/eksik nokta
normalizasyonu, geçmiş listesi (limit/404) ve silme (`204`/`404`), çıkmış soru
eşleştiricide soru bölütleme (numaralı/paragraflı, ≤40 sınırı), sıcak sayfa
ağırlıkları, kapsanmayan sorular ve PDF metin çıkarma yolu, `smart` modda
karmaşıklık sınıflandırması (kısa→yerel, uzun sentez→bulut, yedek geçiş) ve
telemetri sayaçları/`GET /api/settings/telemetry` sözleşmesi, not üretiminde
sayfa aralığı filtresi + çevrimdışı map birimi valfi, Ollama zaman aşımının
çözüm öneren mesaja eşlenmesi.

Flutter tarafında (`frontend/test/`): SSE çerçevesi (çok satırlı `data`, `: ping`
heartbeat, keyfi parça sınırları, CRLF, HTTP hata zarfı, abonelik iptali,
`flush()` tampon kaybı ve akış ortasında ağ kopması),
bellek içi `drift` ile çevrimdışı not okuma + `PendingReviews` kuyruğunun
çevrimiçi olunca boşalması, ders sayaçlarının yerel tablolardan hesaplanması ve
mock HTTP istemcisiyle tüm yeni `/api` yanıtlarının (ders, quiz, sohbet atıfları,
sağlık, hata zarfı, RFC 5987 dışa aktarma adı) ayrıştırılması; ayrıca çevrimdışı
açılışta kabuğun ve "Çevrimdışı Mod" çubuğunun görünmesi (`app_shell_test.dart`).
Hibrit motor tarafında `LlmSettings`/`HealthStatus` ayrıştırma ve varsayılanları,
`ChatMeta`/`ChatDone`/`NoteDone` olaylarının motor alanları, `GET/PUT/DELETE
/api/settings/llm` ve `POST …/test` istek gövdeleri (anahtar yalnızca doluysa
gönderilir, yanıtta asla ham anahtar yok), motor/fallback rozetlerinin metin ve
renkleri ile belge kartının canlı yüzdesi, terminal olayda **tek** sunucu yenilemesi,
mükerrer terminal olayının yutulması ve hata sonrası **Tekrar dene** akışı test edilir.
Feynman sekmesi için `feynman_test.dart`: yanıt JSON'unun tam ayrıştırılması ve
puan→ustalık eşlemesi (85/65/40 eşikleri), değerlendirmenin yerel önbelleğe
yazılması, `refresh` sonrası upsert + budama, çevrimdışı değerlendirmenin
reddedilip geçmişin yine okunması, silmede `404` toleransı ve `5xx` yayılımı,
ayrıca sonuç ekranında puan/eksik nokta/yanılgı/Sokratik soru/atıf ve geçmiş
kartlarının çizilmesi doğrulanır. Sayfa kanıtı (`pdf_page_preview_test.dart`)
vurgulu PNG, sayfa gezinme/önbellek ve çevrimdışı "Yeniden dene" akışını;
sınav analizi (`exam_analyzer_test.dart`) multipart isteği, sıcak nokta ağırlık
çubuklarını, kapsanmayan soru bölümünü ve eşleşmeden PDF kanıtı açılmasını kapsar.

**Getirim benchmark'ı (`backend/benchmarks/benchmark_retrieval.py`).** 25 soruluk, elle
etiketlenmiş Türkçe altın küme (soru + beklenen dosya/sayfa) ve 3 sentetik ders PDF'i
(15 sayfa). Metrikler: Recall@1/3/5, MRR, nDCG@5, ortalama gecikme, indeks süresi ve tepe
RSS. Karşılaştırma: yalnızca vektör / yalnızca BM25 / hibrit RRF; 300/60, 500/100 ve
900/180 parçalama ayarları. `--live` gerçek bge-m3 embedding'lerini, `--mock` ise
deterministik hash embedding'i kullanır; böylece metrik hattı Ollama olmadan da doğrulanır.
Sonuçlar `benchmarks/results/retrieval.json`.

**Yanıt değerlendirmesi (`benchmark_e2e.py`).** 20 yanıtlanabilir soruda atıf doğruluğu,
atıf kesinliği/geri çağırması ve anahtar kelime kapsamı; 5 bağlam dışı soruda reddetme
doğruluğu, yanlış ret ve uydurma oranı; ayrıca ilk token ve toplam yanıt gecikmesi
(ortalama/medyan). Mock QA kural tabanlıdır; `--live` gerçek `qwen2.5:3b` yanıtlarını aynı
metriklerle ölçer ve sonucu `benchmarks/results/e2e.json` dosyasına yazar.

**Raporlama (`generate_report.py`).** İki JSON'u okur, en iyi hücreyi kalınlaştırır ve
`docs/benchmark_report.md` ile `docs/benchmark_tables.tex` (booktabs) üretir. Rapor,
mock/live modunu ve örneklem büyüklüğünü açıkça etiketler; e2e dosyası yoksa ilgili bölümü
"sonuç bulunamadı" olarak işaretler. `--charts` verilirse (matplotlib kuruluysa)
`docs/charts/` altına üç PNG yazar — getirim metrikleri, gecikme ve uçtan uca
kalite; matplotlib yoksa yalnızca uyarı verip raporu yine üretir.

**Kaynak ölçümü.** Getirim ve e2e CLI'ları `resource.getrusage` ile tepe RSS okur; indeksleme
ve yanıt gecikmeleri `time.perf_counter` ile ölçülür. 8 GB cihazda `--live` koşarken takas
kullanımı `vm_stat`/`memory_pressure` ile ayrıca izlenmelidir.

## 10. Sorun giderme

| Belirti | Neden | Çözüm |
|---|---|---|
| `/health` → `ollama: down` | Ollama çalışmıyor | `ollama serve` (ayrı terminalde) |
| `model not found` | Model indirilmemiş | `ollama pull bge-m3`, `ollama pull qwen2.5:3b` |
| `embedding boyutu uyuşmuyor` hatası | `APP_EMBEDDING_DIM` yanlış | Model ile boyut aynı olmalı (bge-m3 → 1024) |
| Model değişti, sonuçlar bozuldu | Eski vektörler farklı uzayda | `data/chroma` klasörünü sil, PDF'leri yeniden indeksle |
| PDF'te Türkçe karakterler bozuk | Unicode TTF bulunamadı | `APP_EXPORT_FONT_PATH=/yol/DejaVuSans.ttf` |
| Tüm sayfalar OCR'a düşüyor / boş metin | Taranmış PDF | `pip install rapidocr-onnxruntime` + `APP_OCR_ENABLED=true` |
| Yanıtlar çok yavaş, disk takas | Model RAM'e sığmıyor | `APP_LLM_MODEL=qwen2.5:1.5b`, `APP_LLM_MAX_CONCURRENCY=1` |
| Not üretiminde "Yerel LLM yanıt süresi doldu (zaman aşımı)" | Dev kitapta (300+ sayfa) tek istek 600 sn'yi aşıyor | Notlar → **Ders Notu Üret** → **Sayfa Aralığı** girin (ör. 1–60) veya AI Motoru'nu `smart`/`auto` yapıp bulutu etkinleştirin |
| Çevrimdışı not üretimi çok uzun sürüyor | Map birimi sayısı yüksek | `APP_OFFLINE_NOTE_MAX_MAP_UNITS` (varsayılan 12) sınırı uygulanır; daha ayrıntılı not için sayfa aralığı seçin |
| `MissingGreenlet` | Eksik `greenlet` | `requirements.txt` sabit sürümleriyle kur |
| Disk dolu | Model + venv + uploads | `ollama rm` ile kullanılmayan modelleri kaldır |
| Flutter: "Sunucuya ulaşılamıyor" | Backend kapalı veya adres yanlış | Ayarlar → Sunucu; macOS/iOS `127.0.0.1:8000`, Android emülatörü `10.0.2.2:8000` |
| Flutter: `Target of URI doesn't exist: app_database.g.dart` | drift kodu üretilmemiş | `dart run build_runner build --delete-conflicting-outputs` |
| Flutter: yeni alanlar görünmüyor | Yerel önbellek eski | Üstteki yenile düğmesi veya `data/` altındaki yerel SQLite'ı temizle |
| Bulut isteği `401/403` | Anahtar geçersiz veya süresi dolmuş | Ayarlar → **AI Motoru** → anahtarı yeniden gir → **Bağlantıyı test et** |
| Bulut isteği `429` | Ücretsiz kota aşıldı | `auto` modda istek otomatik Ollama'ya düşer; `cloud` modda bekleyin veya modu değiştirin |
| `cloud` modda `503` | Anahtar tanımlı değil | Anahtar girin ya da `auto`/`offline` moduna dönün (sessiz fallback yoktur) |
| macOS'ta ağ isteği engelleniyor | Sandbox entitlement eksik | `Runner/DebugProfile.entitlements` + `Release.entitlements` içinde `com.apple.security.network.client=true`; `CODE_SIGN_ENTITLEMENTS` yolları `Runner/*.entitlements` olmalı |
| `flutter_markdown` çözümlenemiyor | Paket `flutter_markdown_plus` çatalına taşındı | `flutter pub get`; import'lar `package:flutter_markdown_plus/flutter_markdown_plus.dart` |

## 11. Sınırlar ve varsayımlar

- OCR varsayılan olarak **kapalı**; taranmış PDF'ler için opsiyonel `rapidocr-onnxruntime`
  bağımlılığı ve `APP_OCR_ENABLED=true` gerekir.
- Embedding'ler Ollama `/api/embed` üzerinden üretilir. Model değişirse koleksiyon
  yeniden indekslenmelidir (boyut doğrulaması bunu zorunlu kılar).
- Tek kullanıcı/localhost varsayımı: kimlik doğrulama yok, CORS yalnızca localhost.
- Bulut modu **isteğe bağlıdır**; seçildiğinde soru metni ve getirilen bağlam parçaları
  sağlayıcıya gönderilir. `offline` modda dış ağa hiç çıkılmaz ve veri cihazdan ayrılmaz.
  API anahtarı yalnızca `data/llm_settings.json` içinde `0o600` izinlerle saklanır,
  yanıtlarda/günlüklerde maskelenir.
- Flutter istemcisinde not üretimi, PDF indeksleme, RAG sohbeti, çalışma seti
  üretimi, **Feynman puanlaması** ve **sınav analizi** **sunucu + Ollama** gerektirir;
  çevrimdışıyken bu işlemler kapalıdır ama kayıtlı notlar, sohbet geçmişi, flashcard,
  quiz ve Feynman geçmişi tamamen yerelden çalışır.
  Sınav analizi üretici model çağırmaz (yalnızca yerel embedding + BM25) ve sunucu
  tarafında `smart` moddan bağımsızdır: LLM kotası harcamaz.
  Çevrimdışı çözülen SM-2 puanları kuyrukta bekler ve bağlantı gelince gönderilir.
- Kalıcı veriler `APP_DATA_DIR` altında toplanır (`app.db`, `chroma/`, `uploads/`);
  Flutter yerel kopyası cihazdaki `drift` SQLite dosyasındadır.
- Çıktı kalitesi modelin Türkçe yeteneğine bağlıdır; `qwen2.5:3b` 8 GB için önerilen
  dengedir, `1.5b` daha hızlı ama daha yüzeyseldir.

