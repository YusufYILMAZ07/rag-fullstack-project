# Offline Ders Notu — Kaynak Atıflı, %100 Yerel RAG Asistanı

> Öğrencilerin yüklediği PDF ders materyallerinden **kişiselleştirilmiş ders notu** üreten,
> PDF içeriğiyle **kaynak atıflı soru-cevap** yapan ve **internet bağlantısı olmadan**
> çalışan bir bitirme projesi.

**Durum:** Adım 2/4 tamamlandı — backend çekirdeği, PDF/OCR + RAG motoru ve
`/api` uçlarının tamamı (ders, belge, not, sohbet, çalışma) hazır.
Sırada: Adım 3 (Flutter + drift), Adım 4 (RAG benchmark).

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
zorunluluğu, `[DosyaAdı.pdf, s. 12]` biçimli deterministik kaynak listesi, SM-2 aralıklı tekrar
ve JSON doğrulamalı flashcard/quiz üretimi.

---

## 2. Mimari

```
┌────────────────────────────── Flutter (Adım 3) ──────────────────────────────┐
│  macOS / mobil · SSE ile canlı yanıt · drift ile cihaz içi offline önbellek   │
└───────────────────────────────────┬─────────────────────────────────────────┘
                                    │ HTTP + SSE
┌───────────────────────────────────▼─────────────────────────────────────────┐
│                        FastAPI backend (Adım 1–2 ✅)                        │
│  routers/  → ince HTTP katmanı (courses, documents, notes, chat, study)     │
│  services/ → PDF+OCR, ingest, not (map-reduce), çalışma seti, dışa aktarma  │
│  rag/      → chunking · embeddings · Chroma · BM25 · hybrid retriever · QA   │
│  db/       → SQLite (SQLAlchemy 2 async + aiosqlite), WAL, FK cascade        │
└───────────────┬──────────────────────────────────┬──────────────────────────┘
                │ HTTP (localhost)                 │ yerel disk
┌───────────────▼──────────────┐   ┌───────────────▼──────────────────────────┐
│  Ollama (127.0.0.1:11434)    │   │  data/                                   │
│  · qwen2.5:3b  (num_ctx 4096)│   │  · app.db (dersler, belgeler, notlar…)   │
│  · bge-m3      (1024d)       │   │  · chroma/ (kalıcı vektörler)            │
└──────────────────────────────┘   │  · bm25/ (sözcüksel indeks)              │
                                   │  · uploads/<course_id>/<doc_id>.pdf      │
                                   └──────────────────────────────────────────┘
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
├── .gitignore
├── backend/
│   ├── requirements.txt             # TÜM sürümler sabit
│   ├── requirements-dev.txt         # + pytest, ruff
│   ├── pyproject.toml               # pytest asyncio_mode=auto, ruff kuralları
│   ├── .env.example
│   ├── app/
│   │   ├── main.py                  # lifespan, CORS, hata işleyicileri, /health
│   │   ├── deps.py                  # servis kayıt defteri (Depends için)
│   │   ├── core/                    # config, logging, errors, http, utils, enums
│   │   ├── db/                      # base, types (UTC), models, session (WAL/FK)
│   │   ├── schemas/                 # course, document, note, chat, flashcard, health
│   │   ├── rag/                     # chunking, embeddings, vector_store, bm25,
│   │   │                            # retriever (RRF), prompts, qa
│   │   ├── services/                # pdf, ocr, text, ingest, llm, ollama,
│   │   │                            # note (map-reduce), study, srs, export, health
│   │   ├── routers/                 # health + courses/documents/notes/chat/study
│   │   └── assets/fonts/            # PDF export için DejaVuSans (setup indirir)
│   ├── scripts/
│   │   └── smoke_offline.py         # uçtan uca duman testi (PDF → RAG → export)
│   └── tests/                       # 15 test dosyası, 92 test (~4 sn)
├── frontend/                        # Flutter istemcisi (Adım 3); .env → API_BASE_URL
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

# 4) Sunucuyu başlatın
cd backend
.venv/bin/uvicorn app.main:app --reload --port 8000

# 5) Doğrulayın
curl -s http://127.0.0.1:8000/health | python3 -m json.tool
```

Kurulumdan sonra **internet bağlantısı kapatılabilir**; uygulama yalnızca
`127.0.0.1:11434` (Ollama) ve yerel disk ile konuşur (`trust_env=False`, dış istek yok).

### Model seçimi

| Cihaz | `APP_LLM_MODEL` | `APP_LLM_NUM_CTX` | Not |
|---|---|---|---|
| 8 GB RAM (M1 Air) | `qwen2.5:3b` | `4096` | Varsayılan; en iyi hız/başarı dengesi |
| 16 GB+ RAM | `qwen2.5:7b` | `8192` | Daha tutarlı uzun notlar, ~2× yavaş |

> 8 GB cihazda `num_ctx` değerini 4096'nın üzerine çıkarmak bellek baskısı yaratır;
> uzun PDF'ler zaten Map-Reduce ile parça parça işlendiği için gerek yoktur.

### Önemli ortam değişkenleri (`.env`)

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `APP_DATA_DIR` | `./data` | SQLite + Chroma + BM25 + PDF'ler |
| `APP_LLM_MODEL` | `qwen2.5:3b` | Yerel sohbet modeli |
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
| `POST` | `/api/flashcards/{id}/review` | `srs.review` (SM-2 kalite 0–5) |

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

## 7. Yol haritası: Adım 2–4 (Adım 2 tamamlandı)

**Adım 1 (tamamlandı).** PDF/OCR metin çıkarımı, sayfa bazlı parçalama, bge-m3 embedding,
ChromaDB + BM25 hibrit getirimi, Map-Reduce not üretimi, dışa aktarma, `/health` uç noktası,
45 otomatik test ve uçtan uca duman testi (`scripts/smoke_offline.py`).

**Adım 2 (tamamlandı).** `create_app()` altına `settings.api_prefix` (`/api`) ile
şu router'lar bağlanır:

| Router | Uç noktalar | Not |
|---|---|---|
| `courses` | `GET/POST /courses`, `GET/PATCH/DELETE /courses/{id}` | Ders bazlı izolasyon; silme üç katmanı temizler | ✅ |
| `documents` | `GET/POST /courses/{id}/documents`, `GET/DELETE /documents/{id}`, `GET /documents/{id}/status` | SHA-256 mükerrer denetimi, parçalı okuma + 413, SSE ilerleme | ✅ |
| `notes` | `POST /notes`, `POST /notes/stream`, `GET /notes`, `GET/DELETE /notes/{id}`, `GET /notes/{id}/export` | Map-Reduce üretim, SSE aşamaları, md/pdf indirme | ✅ |
| `chat` | `POST /chat/ask`, `POST /chat/ask/stream`, `GET/DELETE /courses/{id}/chat/history` | Atıflı yanıt + SQLite geçmiş | ✅ |
| `study` | `POST /study/generate`, `GET /study/due`, `GET /courses/{id}/flashcards`, `POST /flashcards/{id}/review` | JSON temizleme + 1 retry, SM-2 takvimi | ✅ |

**Geriye dönük uyumluluk yok.** Eski prototipin `/api/v1/...` yolları için uyumluluk
katmanı eklenmedi; Flutter istemcisi Adım 3'te doğrudan yeni `/api` sözleşmesine
taşınacak, böylece iki ayrı sözleşme bakım yükü oluşmaz.

**Adım 3 — Arayüz (Flutter + drift).** Masaüstü/mobil istemci: ders ve dosya yönetimi,
PDF görüntüleyici (atıfa tıklayınca ilgili sayfaya gitme), not düzenleyici, kart çalışma
ekranı ve `drift` ile çevrimdışı önbellek. Tüm ağ trafiği `localhost:8000` (SSE akışı dahil).

**Adım 4 — Ölçüm ve tez metni.** Getirim doğruluğu (Recall@k, MRR), yanıt uygunluğu
(atıf doğruluğu, uydurma oranı) ve kaynak tüketimi (RAM tepe noktası, ilk token gecikmesi,
sayfa başına süre).

## 8. Test ve ölçüm planı

**Otomatik testler (92 test, ~4 sn).**

```bash
cd backend
.venv/bin/python -m pytest -q                          # birim + API testleri
.venv/bin/ruff check app tests scripts                 # lint kapısı
.venv/bin/python scripts/smoke_offline.py              # PDF → Chroma → getirim → export
APP_LLM_MODEL=llama3 .venv/bin/python scripts/smoke_offline.py --with-llm  # + yerel LLM
```

Kapsam: metin normalizasyonu, sayfa bazlı parçalama, Türkçe BM25 kök/stopword davranışı,
RRF füzyonu, LLM JSON çıktısının ayrıştırılması (kod bloğu, kirli çıktı), SM-2 aralıkları,
PDF çıkarımı ve OCR baypası, `ValidationAppError` eşlemesi, atıf normalizasyonu
(`[1]` → `[Dosya.pdf, s. N]`), SSE akışında bölünen atıf işaretlerinin tamponlanması,
`/health` sözleşmesi, Step 1 performans ayarları, ders/belge uçlarının silme ve mükerrer
denetimi, not üretiminin SSE aşamaları + md/pdf dışa aktarma, sohbet atıfları ve geçmişi,
SM-2 tekrar takvimi ile çalışma seti üretiminde bozuk JSON retry davranışı.

**Getirim benchmark'ı (Adım 4'te eklenecek `tests/benchmarks/`).** 30–40 soruluk, elle
etiketlenmiş Türkçe altın küme (soru + beklenen dosya/sayfa). Metrikler: Recall@5,
Recall@10, MRR, yanlış pozitif oranı. Karşılaştırma: yalnızca vektör / yalnızca BM25 /
hibrit RRF. Beklenti: formül ve özel isim içeren sorularda hibrit yaklaşımın Recall@5'te
belirgin kazanç sağlaması.

**Yanıt değerlendirmesi.** 20 soruda atıf doğruluğu (verilen sayfa gerçekten ilgili mi) ve
bağlam dışı sorularda sabit "bulunamadı" cümlesinin yakalanma oranı (uydurma ölçümü).

**Kaynak ölçümü.** Her aşamada RSS okunur (`psutil`), embedding/LLM adımlarında `tracemalloc`
tepe noktası raporlanır; 8 GB cihazda takas kullanımı izlenir.

## 9. Sorun giderme

| Belirti | Neden | Çözüm |
|---|---|---|
| `/health` → `ollama: down` | Ollama çalışmıyor | `ollama serve` (ayrı terminalde) |
| `model not found` | Model indirilmemiş | `ollama pull bge-m3`, `ollama pull qwen2.5:3b` |
| `embedding boyutu uyuşmuyor` hatası | `APP_EMBEDDING_DIM` yanlış | Model ile boyut aynı olmalı (bge-m3 → 1024) |
| Model değişti, sonuçlar bozuldu | Eski vektörler farklı uzayda | `data/chroma` klasörünü sil, PDF'leri yeniden indeksle |
| PDF'te Türkçe karakterler bozuk | Unicode TTF bulunamadı | `APP_EXPORT_FONT_PATH=/yol/DejaVuSans.ttf` |
| Tüm sayfalar OCR'a düşüyor / boş metin | Taranmış PDF | `pip install rapidocr-onnxruntime` + `APP_OCR_ENABLED=true` |
| Yanıtlar çok yavaş, disk takas | Model RAM'e sığmıyor | `APP_LLM_MODEL=qwen2.5:1.5b`, `APP_LLM_MAX_CONCURRENCY=1` |
| `MissingGreenlet` | Eksik `greenlet` | `requirements.txt` sabit sürümleriyle kur |
| Disk dolu | Model + venv + uploads | `ollama rm` ile kullanılmayan modelleri kaldır |

## 10. Sınırlar ve varsayımlar

- OCR varsayılan olarak **kapalı**; taranmış PDF'ler için opsiyonel `rapidocr-onnxruntime`
  bağımlılığı ve `APP_OCR_ENABLED=true` gerekir.
- Embedding'ler Ollama `/api/embed` üzerinden üretilir. Model değişirse koleksiyon
  yeniden indekslenmelidir (boyut doğrulaması bunu zorunlu kılar).
- Tek kullanıcı/localhost varsayımı: kimlik doğrulama yok, CORS yalnızca localhost.
- Kalıcı veriler `APP_DATA_DIR` altında toplanır (`app.db`, `chroma/`, `uploads/`).
- Çıktı kalitesi modelin Türkçe yeteneğine bağlıdır; `qwen2.5:3b` 8 GB için önerilen
  dengedir, `1.5b` daha hızlı ama daha yüzeyseldir.

