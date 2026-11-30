# Adım 4 — RAG benchmark raporu

> Bu dosya `backend/benchmarks/generate_report.py` tarafından üretilir; elle düzenlemeyin.

- Üretim zamanı: **2026-11-30T17:25:10+00:00**
- Mod: **mock (deterministik hash embedding + kural tabanlı QA)**
- Embedding modeli: `mock-hash-256d`
- Değerlendirme: top-k = 5 | 20 yanıtlanabilir + 5 yanıtsız soru

## 1. Veri kümesi

| Belge | Sayfa |
|---|---:|
| Kalkulus.pdf | 6 |
| LineerCebir.pdf | 5 |
| Olasilik.pdf | 4 |

Toplam **15 sayfa**, 3 sentetik Türkçe akademik PDF (kalkülüs, lineer cebir, olasılık). Altın sayfa etiketleri elle yazılmış 25 soruluk kümeyle (`qa_ground_truth.json`) eşleşir; 20 soru yanıtlanabilir, 5 soru bağlam dışıdır ve reddetme ölçümünde kullanılır.

## 2. Yöntem

- **Parçalama:** üretimdeki `build_chunks` (sayfa farkındalıklı, cümle sınırlarına saygılı) üç farklı boyut/örtüşme ayarıyla çalıştırılır.
- **Getirim:** yalnızca vektör (kosinüs), yalnızca BM25 ve hibrit RRF (`k=60`) aynı parçalar ve aynı altın sayfalar üzerinde karşılaştırılır.
- **Metrikler:** Recall@k (sayfa düzeyi), MRR, nDCG@5 ve sorgu başına getirim gecikmesi. Gecikme, sorgu embedding'i + aramayı içerir; indeks kurma süresi ayrı verilir.

## 3. Getirim sonuçları

| Parçalama | Yöntem | R@1 | R@3 | R@5 | MRR | nDCG@5 | Ort. ms |
|---|---|---:|---:|---:|---:|---:|---:|
| 300/60 | Vektör (mock-hash) ★ | 0.750 | 0.950 | 1.000 | 0.863 | 0.898 | 0.66 |
| 300/60 | BM25 | 0.750 | 0.850 | 0.900 | 0.810 | 0.832 | 0.15 |
| 300/60 | Hibrit (RRF) | 0.850 | 0.900 | 0.950 | 0.877 | 0.894 | 0.78 |
| 500/100 | Vektör (mock-hash) | 0.850 | 0.950 | 0.950 | 0.900 | 0.913 | 0.49 |
| 500/100 | BM25 | 0.850 | 0.850 | 0.900 | 0.860 | 0.869 | 0.12 |
| 500/100 | Hibrit (RRF) | 0.800 | 0.850 | 0.950 | 0.845 | 0.870 | 0.56 |
| 900/180 | Vektör (mock-hash) | 0.850 | 0.950 | 0.950 | 0.900 | 0.913 | 0.42 |
| 900/180 | BM25 | 0.850 | 0.850 | 0.900 | 0.860 | 0.869 | 0.20 |
| 900/180 | Hibrit (RRF) | 0.800 | 0.850 | 0.950 | 0.845 | 0.870 | 0.59 |

★ En yüksek Recall@5: **Vektör (mock-hash)** = 1.000 (parçalama 300/60, 31 parça).

Parça sayıları: 300/60 → 31 parça, 500/100 → 16 parça, 900/180 → 15 parça.

## 4. Uçtan uca yanıt ve atıf

- Getirim yöntemi: `hybrid_rrf` | top-k = 5 | parçalama 900/180
- QA modeli: `mock-extractive-qa` | mod: **mock (deterministik hash embedding + kural tabanlı QA)**

| Metrik | Değer |
|---|---:|
| Atıf doğruluğu | 80.0% |
| Atıf kesinliği | 80.0% |
| Atıf geri çağırma | 80.0% |
| Anahtar kelime kapsamı | 83.3% |
| Yanlış ret oranı | 0.0% |
| Reddetme doğruluğu (yanıtsız) | 100.0% |
| Uydurma oranı (1 - reddetme) | 0.0% |
| İlk token (ort./med.) | 2.2 / 2.2 ms |
| Toplam yanıt (ort./med.) | 92.5 / 101.6 ms |
| Getirim gecikmesi (ort.) | 0.9 ms |

Soru sayısı: 20 yanıtlanabilir + 5 yanıtsız. Atıf doğruluğu, yanıtı en az bir **doğru** sayfa atfı içeren soruların oranıdır; uydurma oranı, yanıtsız sorularda reddetme cümlesinin üretilmediği durumların oranıdır.

### Atıfı ıskalayan sorular

| Soru | Verilen atıf | Altın sayfa |
|---|---|---|
| q02 | Kalkulus.pdf s.2 | Kalkulus.pdf s.1 |
| q05 | Kalkulus.pdf s.6 | Kalkulus.pdf s.3 |
| q11 | LineerCebir.pdf s.5 | LineerCebir.pdf s.3 |
| q12 | LineerCebir.pdf s.2 | LineerCebir.pdf s.3 |

## 5. Kaynak tüketimi

| Ölçüm | Değer |
|---|---:|
| Getirim süreci tepe RSS | 104.4 MB |
| İndeks kurma (300/60) | 0.015 sn |
| İndeks kurma (500/100) | 0.012 sn |
| İndeks kurma (900/180) | 0.011 sn |
| Uçtan uca süreç tepe RSS | 104.3 MB |

## 6. Sınırlar

- **Mock modu** anlamsal bir model değildir: deterministik hash tabanlı embedding yalnızca ölçüm hattının uçtan uca çalıştığını doğrular. Tablodaki mutlak değerler `bge-m3` performansı olarak yorumlanmamalıdır; karşılaştırma, aynı koşullarda üç yöntemin göreli davranışını gösterir.
- Korpus 15 sayfa ve 25 soru ile küçüktür; sonuçlar istatistiksel olarak genellenemez. Gerçek ders PDF'leriyle `--live` modu hedeflenir.
- Gecikmeler bu makinenin (Codespaces/Linux) CPU'sunda ölçülür; 8 GB M1 Air'deki gerçek gecikmeler için aynı komutlar `--live` ile tekrarlanmalıdır.
- Uydurma ölçümü yalnızca sabit reddetme cümlesini arar; modelin yanlış ama kendinden emin yanıtları ayrıca incelenmelidir.

## 7. Yeniden üretme

```bash
cd backend
.venv/bin/python -m benchmarks.dataset.generate_sample_pdfs   # PDF'ler
.venv/bin/python -m benchmarks.benchmark_retrieval --mock
.venv/bin/python -m benchmarks.benchmark_e2e --mock
.venv/bin/python -m benchmarks.generate_report
.venv/bin/python -m benchmarks.generate_report --charts  # PNG grafikler

# Gerçek modeller (Ollama: bge-m3 + qwen2.5:3b):
.venv/bin/python -m benchmarks.benchmark_retrieval --live
.venv/bin/python -m benchmarks.benchmark_e2e --live --limit 10
```

