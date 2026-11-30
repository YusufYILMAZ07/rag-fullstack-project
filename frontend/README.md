# Ders Asistanı — Flutter + `drift` istemcisi (Adım 3/4)

`backend/` altındaki yerel RAG sunucusunun **%100 offline-first** masaüstü ve
mobil istemcisi. Her okuma önce cihazdaki `drift` (SQLite) önbelleğinden gelir;
sunucu erişilebilirse arka planda `/api` çağrılarıyla güncellenir. Sunucu
kapalıyken uygulama çökmez: kayıtlı notlar, sohbet geçmişi, flashcard ve quiz
çalışmaya devam eder; çevrimdışı verilen SM-2 puanları kuyrukta bekler.

## 1. Gereksinimler

| Araç | Sürüm | Not |
|---|---|---|
| Flutter SDK | 3.35+ (Dart 3.11+) | `flutter --version` ile doğrula |
| Xcode + CocoaPods | macOS'ta güncel | `flutter run -d macos` için |
| Backend | `../backend/` venv + Ollama | Not üretimi, RAG ve çalışma seti üretimi sunucu ister |

Sunucuyu kök dizinden tek komutla başlatabilirsin:

```bash
cd ..                 # depo kökü
./start_local.sh      # Ollama + FastAPI + /health kontrolü
```

## 2. macOS'ta çalıştırma (önerilen)

```bash
cd frontend
flutter pub get

# drift kodu yalnızca şema değiştiğinde üretilir; app_database.g.dart depoda.
dart run build_runner build --delete-conflicting-outputs

flutter analyze          # "No issues found!"
flutter test             # SSE, offline kuyruk, API istemcisi, kabuk
flutter run -d macos     # M1 Air masaüstü hedefi
```

İlk macOS derlemesinde imzalama gerekmez (debug). Yerel ağ izinleri
`macos/Runner/DebugProfile.entitlements` + `Release.entitlements` içinde hazır:
`com.apple.security.network.client` ve
`com.apple.security.files.user-selected.read-write`.

Diğer hedefler: `flutter run -d <cihaz>` (iOS/Android). Android emülatöründe
sunucu adresi `http://10.0.2.2:8000` olmalıdır.

## 3. Sunucu adresi

Öncelik sırası:

1. `--dart-define=API_BASE_URL=http://...`
2. Uygulama içi **Ayarlar → Sunucu** (`SharedPreferences`'ta kalıcı)
3. Platform varsayılanı:
   - Android emülatörü → `http://10.0.2.2:8000`
   - macOS / iOS / masaüstü → `http://127.0.0.1:8000`

`frontend/.env` zorunlu değildir; yalnızca `--dart-define-from-file=.env` ile
okunur.

## 4. Mimari (`lib/`)

```
core/
  config/app_config.dart      # API_BASE_URL + kalıcı sunucu adresi
  theme/app_theme.dart        # Material 3 aydınlık/karanlık tema
  network/sse_client.dart     # event:/data: + ": ping"; iptalde kaynağı kapatır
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
  courses/ documents/ notes/ chat/ study/ common/
```

### drift ve kod üretimi

- Şema `data/local/app_database.dart` içinde; üretilen dosya
  `data/local/app_database.g.dart` **depoda tutulur**.
- Tablo/kolon değiştirdiysen:
  `dart run build_runner build --delete-conflicting-outputs`.
- `flutter test` bellek içi veritabanı kullanır
  (`AppDatabase(NativeDatabase.memory())`), gerçek dosyaya dokunmaz.

### Ağ ve akış sağlamlığı

- `ApiClient` JSON ve SSE için **tek** `http.Client` kullanır; dışarıdan
  istemci verilmediyse `close()` yalnızca kendi oluşturduğu istemciyi kapatır.
- `SseClient.connect()` iptal edildiğinde `finally` bloğu HTTP aboneliğini
  kapatır; `flush()` tamponda kalan olayları kaybetmez.
- Akış sırasında `ClientException`/`SocketException` → `ApiException.network`
  (arayüz çevrimdışı moda geçer, kullanıcının sorusu girişe geri yüklenir).
- `documentsProvider`, `notesProvider`, `chatHistoryProvider`,
  `flashcardsProvider`, `quizProvider` **autoDispose**: ders değiştikçe eski
  `drift` abonelikleri bellekte birikmez.

### Çevrimdışı SM-2 kuyruğu

Kart puanı önce yerelde SM-2 ile uygulanır ve `PendingReviews` tablosuna
yazılır. `SyncController` 20 saniyede bir `GET /health/live` yoklar; çevrimiçi
olduğunda **kuyrukta bekleyen puan varsa** `POST /api/flashcards/{id}/review`
ile gönderir, sunucunun döndürdüğü takvimi yerel karta yazar. Kart sunucuda
yoksa (404) kuyruk satırı düşürülür; senkron hatası `state.error` alanına
yazılır ve arayüzde gösterilir (yutulmaz).

## 5. Ekranlar

| Sekme | İçerik |
|---|---|
| Dersler | Sistem sağlığı rozetleri (Ollama, `qwen2.5:3b`, `bge-m3`, ChromaDB, OCR, online/offline), ders kartları, yeni ders, düzenleme, onaylı silme, tema ve sunucu ayarı. Hata durumunda **"Yeniden Dene"** birincil aksiyondur |
| Belgeler | Çoklu PDF yükleme, SHA-256 mükerrer (409) uyarısı, `/documents/{id}/status` SSE canlı ilerleme, silme, hata kartı |
| Notlar | Cornell / sınav özeti / detaylı + odak seçimi, `/notes/stream` aşamaları + canlı Markdown, offline okuma, `.md`/`.pdf` dışa aktarma, hata kartı |
| Sohbet | `/chat/ask/stream` kelime kelime yanıt (yalnızca aktif balon yeniden çizilir), genişletilebilir atıf kartları, **Durdur** düğmesi, otomatik kaydırma yalnızca kullanıcı en alttaysa, hata durumunda soru girişe geri yüklenir, geçmişi temizleme oturumu sıfırlar |
| Çalışma | Flashcard üretimi + 4 SM-2 puanı (offline), 4 şıklı quiz, açıklama ve skor özeti, hata kartı |

## 6. Platform notları

- **macOS**: App Sandbox açık; ağ istemcisi ve kullanıcı seçimli dosya izinleri
  `*.entitlements` dosyalarında verilmiştir.
- **iOS**: `Info.plist` içinde `NSAllowsLocalNetworking` ve yerel ağ açıklaması
  vardır (HTTP localhost için).
- **Android**: `usesCleartextTraffic="true"` (emülatörde `10.0.2.2:8000`).
- `dart:io` (SocketException eşlemesi) nedeniyle istemci **web hedefi
  desteklemez**; `sqlite3_flutter_libs` ve `file_picker` de masaüstü/mobil
  hedeflidir.

## 7. Testler

```bash
flutter test
```

| Dosya | Kapsam |
|---|---|
| `test/sse_client_test.dart` | `event:`/`data:`, çok satırlı veri, `: ping`, CRLF, parçalı UTF-8, `flush()` tampon kaybı, HTTP hata zarfı, abonelik iptali, akış ortasında ağ kopması |
| `test/api_client_test.dart` | Mock HTTP ile `/api` yanıtlarının ayrıştırılması, hata eşlemesi, RFC 5987 dosya adı |
| `test/offline_sync_test.dart` | Bellek içi `drift`: offline not okuma, SM-2 kuyruğu, çevrimiçi olunca senkron |
| `test/app_shell_test.dart` | Çevrimdışı açılışta kabuk ve "Çevrimdışı Mod" çubuğu |

Backend testleri (`cd ../backend`):
`.venv/bin/python -m pytest -q -k "not smoke"` ve
`.venv/bin/ruff check app tests scripts benchmarks`.

## 8. Sorun giderme

| Belirti | Çözüm |
|---|---|
| `Target of URI doesn't exist: app_database.g.dart` | `dart run build_runner build --delete-conflicting-outputs` |
| `Sunucuya ulaşılamıyor` | `../start_local.sh` çalışıyor mu? Ayarlar → Sunucu |
| SSE yanıtı akmıyor, sonra hata | Backend günlüğü: `/tmp/ders-asistani-backend.log`; `/health` → `ollama` |
| `flutter run -d macos` derlenmiyor | `cd macos && pod install`; Xcode komut satırı araçları |
| Eski veriler görünüyor | Üstteki yenile; gerekirse uygulamanın yerel `drift` dosyasını sil |
| Not/quiz üretimi kapalı | Bu işlemler sunucu + Ollama gerektirir (çevrimdışı tasarım gereği) |
