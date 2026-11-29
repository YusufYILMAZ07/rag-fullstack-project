# Ders Asistanı — Flutter + `drift` istemcisi (Adım 3/4)

`backend/` altındaki yerel RAG sunucusunun **%100 offline-first** masaüstü ve
mobil istemcisi. Her okuma önce cihazdaki `drift` (SQLite) önbelleğinden gelir;
sunucu erişilebilirse arka planda `/api` çağrılarıyla güncellenir. Sunucu
kapalıyken uygulama çökmez: kayıtlı notlar, sohbet geçmişi, flashcard ve quiz
çalışmaya devam eder.

## 1. Çalıştırma

```bash
cd frontend
flutter pub get
dart run build_runner build --delete-conflicting-outputs   # drift kodu (şema değiştiyse)
flutter analyze
flutter test
flutter run -d macos        # masaüstü; Android/iOS için: flutter run -d <cihaz>
```

Backend'i önce başlatın:

```bash
cd ../backend
.venv/bin/uvicorn app.main:app --port 8000
```

## 2. Sunucu adresi

Öncelik sırası:

1. `--dart-define=API_BASE_URL=http://...`
2. Uygulama içi **Ayarlar → Sunucu** (`SharedPreferences`)
3. Platform varsayılanı:
   - Android emülatörü → `http://10.0.2.2:8000`
   - macOS / iOS / masaüstü → `http://127.0.0.1:8000`

`frontend/.env` yalnızca `--dart-define-from-file=.env` ile kullanılır ve
zorunlu değildir.

## 3. Mimari (`lib/`)

```
core/
  config/app_config.dart      # API_BASE_URL + kalıcı sunucu adresi
  theme/app_theme.dart        # Material 3 aydınlık/karanlık tema
  network/sse_client.dart     # event:/data: + ": ping" ayrıştırıcı
  network/api_exception.dart  # backend hata zarfı → Türkçe mesaj
  sm2.dart                    # backend services/srs.py ile birebir SM-2
data/
  models.dart                 # arayüz modelleri
  local/app_database.dart     # drift şeması (7 tablo + PendingReviews)
  remote/api_client.dart      # /health + tüm /api uçları (SSE dahil)
  repositories/               # offline-first ders/belge/not/sohbet/çalışma
providers/                    # Riverpod + SyncController
features/
  shell/                      # NavigationRail / NavigationBar kabuğu
  courses/ documents/ notes/ chat/ study/
```

### Çevrimdışı SM-2 kuyruğu

Kart puanı önce yerelde SM-2 ile uygulanır ve `PendingReviews` tablosuna
yazılır. `GET /health/live` başarılı olduğunda `SyncController` kuyruğu
`POST /api/flashcards/{id}/review` ile boşaltır, sunucunun döndürdüğü takvimi
yerel karta yazar. Kart sunucuda yoksa (404) kuyruk satırı düşürülür.

## 4. Ekranlar

| Sekme | İçerik |
|---|---|
| Dersler | Sistem sağlığı rozetleri (Ollama, `qwen2.5:3b`, `bge-m3`, ChromaDB, OCR, online/offline), ders kartları (belge/not/tekrar sayıları), yeni ders, düzenleme, onaylı silme, tema ve sunucu ayarı |
| Belgeler | Çoklu PDF yükleme, SHA-256 mükerrer (409) uyarısı, `/documents/{id}/status` SSE canlı ilerleme, silme |
| Notlar | Cornell / sınav özeti / detaylı + odak seçimi, `/notes/stream` aşamaları + canlı Markdown, offline okuma, `.md`/`.pdf` dışa aktarma |
| Sohbet | `/chat/ask/stream` kelime kelime yanıt, genişletilebilir atıf kartları, yerel geçmiş, temizleme |
| Çalışma | Flashcard üretimi + 4 SM-2 puanı (offline), 4 şıklı quiz, açıklama ve skor özeti |

## 5. Platform notları

- **macOS**: App Sandbox açık; `macos/Runner/*.entitlements.xml` içinde
  `com.apple.security.network.client` ve
  `com.apple.security.files.user-selected.read-write` verilmiştir.
- **iOS**: `Info.plist` içinde `NSAllowsLocalNetworking` ve yerel ağ açıklaması
  eklidir (HTTP localhost için).
- **Android**: `usesCleartextTraffic="true"` (emülatörde `10.0.2.2:8000`).

## 6. Testler

```bash
flutter test
```

- `test/sse_client_test.dart` — `event:`/`data:`, çok satırlı veri, `: ping`,
  CRLF, parçalı UTF-8, HTTP hata zarfı, abonelik iptali.
- `test/offline_sync_test.dart` — bellek içi `drift`: offline not okuma,
  SM-2 kuyruğu, çevrimiçi olunca senkron, ders sayaçları.
- `test/api_client_test.dart` — mock HTTP ile `/api` yanıtlarının ayrıştırılması
  ve hata eşlemesi.
- `test/app_shell_test.dart` — çevrimdışı açılışta kabuğun ve "Çevrimdışı Mod"
  çubuğunun görünmesi.
