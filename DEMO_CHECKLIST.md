# Jüri Demo Kontrol Listesi — 5 dakikalık canlı akış

> Amaç: **Wi-Fi kapalıyken** tüm hattın (PDF → SSE → Map-Reduce not → kaynak
> atıflı soru → offline çalışma → SM-2 senkronu) çalıştığını göstermek.
> Toplam süre ~5 dakika; her adımın süresi ve söylenecek tek cümle yazılı.

## 0) Demo öncesi (demo GÜNÜ değil, bir kez hazırlanır)

```bash
# Modeller (tek seferlik, internet gerekir)
ollama pull bge-m3
ollama pull qwen2.5:3b

# Backend + Ollama tek komut
./start_local.sh
```

- [ ] `curl -s http://127.0.0.1:8000/health | python3 -m json.tool` → `ollama`,
      `llm`, `embedding`, `chromadb` bileşenleri **ok**.
- [ ] Flutter istemcisi açılıyor: `cd frontend && flutter run -d macos`.
- [ ] Demo dersi hazır: 2–3 PDF yüklenmiş, indeksleme bitmiş
      (`/documents/{id}/status` → `ready`).
- [ ] Isınma: Sohbet sekmesinde bir soru sorup yanıtı tamamen alın
      (**ilk token 30–60 sn sürebilir; jüri önünde soğuk model gösterme**).
- [ ] Not üretimini bir kez çalıştır (Map-Reduce ilk seferde yavaştır).
- [ ] Flutter'da **Ayarlar → Sunucu** doğru adres (`http://127.0.0.1:8000`).

## 1) Açılış — 0:00–0:30

- [ ] Wi-Fi'ı kapat: menü çubuğu → Wi-Fi → **Kapat**. (Sunucu localhost'ta,
      internet gerekmiyor.)
- [ ] Uygulamanın üstünde **"Çevrimdışı Mod"** şeridinin **çıkmadığını**
      göster: backend çalışıyor ama internet yok → çevrimiçi kalır.
- [ ] Söylenecek cümle: *"Tüm modeller cihazda; internet kapalıyken de aynı
      akış çalışıyor."*

## 2) PDF yükleme + SSE ilerlemesi — 0:30–1:30

- [ ] **Belgeler** sekmesi → **PDF Yükle** → yeni bir PDF seç.
- [ ] İlerleme çubuğunun sayfa sayfa aktığını göster (`event: progress`).
- [ ] Aynı PDF'i tekrar yüklemeyi dene → **409 "Bu PDF zaten yüklü"**
      (SHA-256 mükerrer denetimi).
- [ ] Söylenecek cümle: *"Yükleme 202 ile kuyruğa girer, indeksleme SSE ile
      canlı raporlanır; aynı dosya ikinci kez indekslenmez."*

## 3) Cornell notu + PDF dışa aktarma — 1:30–2:30

- [ ] **Notlar** → **Not Üret** → format **Cornell**, odak **Sınav**.
- [ ] SSE aşamaları görünsün: `mapping` → `reducing` → canlı Markdown.
- [ ] Notu aç → **PDF olarak indir** → dosyayı jüriye göster
      (Türkçe karakterler bozulmamış olmalı).
- [ ] Söylenecek cümle: *"Uzun PDF'ler Map-Reduce ile bölüm bölüm özetlenir;
      bağlam penceresi sınırı yok, her özet sayfa referansı taşır."*

## 4) Kaynak atıflı soru — 2:30–3:30

- [ ] **Sohbet** → "Türevin limit tanımı nedir?" gibi **PDF'te olan** bir soru.
- [ ] Yanıtın kelime kelime aktığını, atıf kartlarının
      `[Dosya.pdf, s. N]` biçiminde geldiğini göster; bir kartı genişlet.
- [ ] Söylenecek cümle: *"Yanıt yalnızca yüklenen PDF'lerden üretilir; her
      iddia dosya + sayfa atfıyla gelir."*

## 5) Tuzak soru (uydurma engeli) — 3:30–4:00

- [ ] "Fransa'nın başkenti neresidir?" veya dersle ilgisiz bir soru sor.
- [ ] Beklenen: **"Bu bilgi yüklediğin materyallerde bulunamadı."** ve atıf yok.
- [ ] Söylenecek cümle: *"Bağlamda yoksa model uydurmuyor; sabit reddetme
      cümlesi ve `grounded=false` dönüyor."*

## 6) Offline flashcard + quiz — 4:00–4:40

- [ ] **Çalışma** → mevcut kartlarda 4 SM-2 puanından birini ver
      (**internet kapalı**, puan yerelde uygulanır).
- [ ] **Mini Quiz** sekmesinde bir soruyu yanıtla; açıklama ve skor görünsün.
- [ ] **Feynman** sekmesinde bir konuyu 2–3 cümleyle anlat → puan, ustalık rozeti,
      eksik nokta ve kavram yanılgısı kartları gelsin (bu adım sunucu ister; bağlantı
      **açıkken** göster). Sonra **bağlantıyı kapat** ve aynı sekmedeki geçmişi aç:
      kayıt yerelden okunur, değerlendirme düğmesi yerine çevrimdışı uyarısı görünür.
- [ ] Söylenecek cümle: *"Tekrar takvimi cihazda SM-2 ile güncelleniyor; puanlama
      ders materyaline dayandığı için sunucuda yapılıyor, geçmiş ise cihazda
      önbellekleniyor — sunucu yokken de çalışır."*

## 7) Yeniden açılışta SM-2 senkronu — 4:40–5:00

- [ ] Uygulamayı kapat/aç (veya bağlantıyı geri getir) → `SyncController`
      `/health/live` görür, kuyruğu **otomatik** gönderir.
- [ ] Terminalde kanıt (isteğe bağlı):
      `grep "review" /tmp/ders-asistani-backend.log | tail -5`
- [ ] Söylenecek cümle: *"Çevrimdışı verilen puanlar `PendingReviews`
      kuyruğunda bekler; bağlantı gelince tek tek gönderilip kuyruktan düşer."*

## Yedek plan (bir şey ters giderse)

| Belirti | Hızlı çözüm |
|---|---|
| İlk yanıt çok yavaş | "Model ısınıyor" de; önceden ısıtılmış sohbet sekmesine dön |
| `/health` → `ollama: down` | `ollama serve` (ayrı terminal) veya `./start_local.sh` |
| Model yüklenemedi (bellek) | `APP_LLM_MODEL=qwen2.5:1.5b` ile yeniden başlat |
| SSE akışı kopuk göründü | Sayfayı yenile; geçmiş yerelden anında gelir |
| PDF export'ta bozuk karakter | `APP_EXPORT_FONT_PATH` ile DejaVuSans göster |
| Flutter "Sunucuya ulaşılamıyor" | Ayarlar → Sunucu → `http://127.0.0.1:8000` |

## Demo sonrası

```bash
# Ctrl+C ile backend + Ollama kapanır (start_local.sh trap'i).
git status --short           # demo sırasında dosya değişmediğini doğrula
```
