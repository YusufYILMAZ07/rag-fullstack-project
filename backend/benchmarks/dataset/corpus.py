"""Sentetik Türkçe akademik korpus (3 PDF, 15 sayfa).

İçerik, ``qa_ground_truth.json`` dosyasındaki 20 yanıtlanabilir sorunun
cevabını **birebir** ilgili sayfada barındıracak şekilde yazılmıştır. Böylece
getirim benchmark'ı gerçek sayfa etiketleriyle ölçülür; testler her altın
anahtar kelimenin o sayfada geçtiğini doğrular.

Korpus üç farklı akademik alanı kapsar:

* Kalkülüs (limit, türev, integral) — 6 sayfa
* Lineer cebir (vektör, matris, determinant, özdeğer) — 5 sayfa
* Olasılık ve istatistik (aksiyom, Bayes, varyans, normal dağılım) — 4 sayfa
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DATASET_DIR = Path(__file__).resolve().parent
PDF_DIR = DATASET_DIR / "pdfs"
GROUND_TRUTH_PATH = DATASET_DIR / "qa_ground_truth.json"


@dataclass(frozen=True, slots=True)
class PageSpec:
    """Tek bir PDF sayfasının başlığı ve paragrafları."""

    heading: str
    paragraphs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DocumentSpec:
    """Bir ders PDF'i: dosya adı, belge kimliği ve sayfalar."""

    file_name: str
    doc_id: str
    title: str
    pages: tuple[PageSpec, ...]


DOCUMENTS: tuple[DocumentSpec, ...] = (
    DocumentSpec(
        file_name="Kalkulus.pdf",
        doc_id="doc-kalkulus",
        title="Kalkülüs I — Limit, Türev ve İntegral",
        pages=(
            PageSpec(
                heading="1. Limit ve Süreklilik",
                paragraphs=(
                    "Bir f fonksiyonunun x=a noktasındaki limiti L ise, x a değerine "
                    "yaklaşırken f(x) değerleri L sayısına yaklaşır. Limitin var olması "
                    "için soldan limit ile sağdan limitin eşit olması gerekir.",
                    "f fonksiyonu x=a noktasında tanımlıysa, limiti varsa ve bu limit "
                    "değeri f(a) değerine eşitse f fonksiyonu a noktasında süreklidir. "
                    "Polinom fonksiyonları her gerçek sayıda süreklidir.",
                    "Sıkıştırma teoremi: g(x) ≤ f(x) ≤ h(x) ve g ile h fonksiyonlarının "
                    "aynı L limiti varsa, f fonksiyonunun da limiti L olur.",
                ),
            ),
            PageSpec(
                heading="2. Türev Tanımı",
                paragraphs=(
                    "f fonksiyonunun x=a noktasındaki türevi, f'(a) = lim_{h→0} "
                    "[f(a+h) − f(a)] / h limiti olarak tanımlanır. Bu limit sonlu bir "
                    "sayı ise f fonksiyonu a noktasında türevlenebilirdir.",
                    "Türev, grafiğe çizilen teğet doğrusunun eğimini ve anlık değişim "
                    "oranını verir. Türevlenebilirlik sürekliliği gerektirir; ancak her "
                    "sürekli fonksiyon türevlenebilir değildir.",
                    "Örnek: f(x)=x^2 için f'(x)=2x ve f'(3)=6 olur.",
                ),
            ),
            PageSpec(
                heading="3. Türev Kuralları",
                paragraphs=(
                    "Sabit kuralı (c)'=0, kuvvet kuralı (x^n)'=n·x^{n−1} biçimindedir.",
                    "Çarpım kuralı: (u·v)' = u'v + uv'. Bölüm kuralı: "
                    "(u/v)' = (u'v − uv')/v^2, burada v≠0 olmalıdır.",
                    "Zincir kuralı: y=f(g(x)) ise dy/dx = f'(g(x))·g'(x) olur. "
                    "Örneğin sin(3x) fonksiyonunun türevi 3·cos(3x) biçimindedir.",
                ),
            ),
            PageSpec(
                heading="4. Belirli İntegral",
                paragraphs=(
                    "Bir [a,b] aralığında f fonksiyonunun Riemann integrali, aralığın n "
                    "eşit alt aralığa bölünmesiyle kurulan toplamların n→∞ limitidir: "
                    "∫_a^b f(x) dx.",
                    "Belirli integral, eğri ile x ekseni arasında kalan işaretli alanı "
                    "verir. Aralıkta sürekli olan her fonksiyon integrallenebilirdir.",
                    "Temel özellikler: ∫_a^b f(x) dx = −∫_b^a f(x) dx ve "
                    "∫_a^a f(x) dx = 0.",
                ),
            ),
            PageSpec(
                heading="5. Kalkülüsün Temel Teoremi",
                paragraphs=(
                    "F(x)=∫_a^x f(t) dt tanımlanırsa F'(x)=f(x) olur. Bu sonuç, türev "
                    "ile integral işlemlerinin birbirinin tersi olduğunu gösterir.",
                    "Newton-Leibniz formülü: ∫_a^b f(x) dx = F(b) − F(a); burada F, f "
                    "fonksiyonunun bir ilkel fonksiyonudur.",
                    "Örnek: ∫_0^1 2x dx = [x^2]_0^1 = 1.",
                ),
            ),
            PageSpec(
                heading="6. İntegral Uygulamaları",
                paragraphs=(
                    "İki eğri arasındaki alan, ∫_a^b |f(x)−g(x)| dx belirli integrali "
                    "ile hesaplanır. Burada üstteki eğri ile alttaki eğri arasındaki "
                    "dikey uzaklık toplanır.",
                    "Dönel cismin hacmi disk yöntemiyle V = π∫_a^b [f(x)]^2 dx olarak "
                    "bulunur.",
                    "Bir fonksiyonun [a,b] aralığındaki ortalama değeri "
                    "f_ort = (1/(b−a))∫_a^b f(x) dx formülüyle hesaplanır.",
                ),
            ),
        ),
    ),
    DocumentSpec(
        file_name="LineerCebir.pdf",
        doc_id="doc-lineer-cebir",
        title="Lineer Cebir — Vektörler, Matrisler ve Özdeğerler",
        pages=(
            PageSpec(
                heading="1. Vektörler ve İç Çarpım",
                paragraphs=(
                    "Vektör, büyüklüğü ve yönü olan geometrik bir nesnedir. "
                    "u=(u1,u2) ve v=(v1,v2) için iç çarpım u·v = u1v1 + u2v2 "
                    "biçiminde hesaplanır.",
                    "İç çarpım sıfıra eşitse iki vektör birbirine diktir. Ayrıca "
                    "u·u = ||u||^2 ve ||u|| = sqrt(u·u) eşitlikleri geçerlidir.",
                    "İki vektör arasındaki açı cosθ = (u·v)/(||u||·||v||) formülüyle "
                    "bulunur.",
                ),
            ),
            PageSpec(
                heading="2. Matrisler ve Devrik",
                paragraphs=(
                    "m×n matris, m satır ve n sütundan oluşan bir sayı tablosudur. "
                    "A matrisinin devriği A^T olup satırlar sütun, sütunlar satır olur.",
                    "Devrik işleminin özellikleri: (A^T)^T=A ve (AB)^T=B^T A^T. "
                    "Bu sıralama değişimi matris çarpımının tanımından kaynaklanır.",
                    "Kare matrisin köşegen dışındaki tüm elemanları sıfırsa bu matrise "
                    "köşegen matris denir.",
                ),
            ),
            PageSpec(
                heading="3. Determinant ve Ters Matris",
                paragraphs=(
                    "2×2 A=[[a,b],[c,d]] matrisi için det(A)=ad−bc olur. Determinant "
                    "sıfırdan farklıysa A matrisi tersinirdir.",
                    "Ters matris A^{-1} = (1/det(A))·[[d,−b],[−c,a]] biçiminde "
                    "yazılır ve A·A^{-1}=I eşitliği sağlanır.",
                    "Determinant çarpım özelliği det(AB)=det(A)·det(B) biçimindedir. "
                    "Bir satır tamamen sıfırsa determinant sıfır olur.",
                ),
            ),
            PageSpec(
                heading="4. Lineer Denklem Sistemleri",
                paragraphs=(
                    "Gauss yok etme yöntemi, satır işlemleriyle katsayı matrisini üst "
                    "üçgen forma getirir; ardından geri yerine koyma adımı uygulanır.",
                    "Sistem tutarlıysa en az bir çözüm vardır. Serbest değişken "
                    "bulunuyorsa sonsuz sayıda çözüm elde edilir.",
                    "A·x = b sisteminin tek çözümünün olması için det(A)≠0 olması "
                    "gerekir.",
                ),
            ),
            PageSpec(
                heading="5. Özdeğer ve Özvektör",
                paragraphs=(
                    "A matrisi için A·x = λ·x denklemini sağlayan sıfırdan farklı x "
                    "vektörüne özvektör, λ sayısına özdeğer denir.",
                    "Özdeğerler, det(A−λI)=0 karakteristik denkleminin kökleridir.",
                    "Simetrik bir matrisin farklı özdeğerlere ait özvektörleri "
                    "birbirine diktir.",
                ),
            ),
        ),
    ),
    DocumentSpec(
        file_name="Olasilik.pdf",
        doc_id="doc-olasilik",
        title="Olasılık ve İstatistik — Olasılık, Bayes ve Normal Dağılım",
        pages=(
            PageSpec(
                heading="1. Olasılık Aksiyomları",
                paragraphs=(
                    "Örnek uzay S ve olasılık ölçüsü P için 0≤P(A)≤1, P(S)=1 ve "
                    "ayrık olaylar için P(A∪B)=P(A)+P(B) aksiyomları geçerlidir.",
                    "Tümleyen kuralı P(A')=1−P(A) biçimindedir; boş olayın olasılığı "
                    "sıfırdır.",
                    "Eş olasılıklı sonuçlarda bir A olayının olasılığı P(A)=|A|/|S| "
                    "oranıyla hesaplanır.",
                ),
            ),
            PageSpec(
                heading="2. Koşullu Olasılık ve Bayes",
                paragraphs=(
                    "P(A)>0 olmak koşuluyla koşullu olasılık P(B|A)=P(A∩B)/P(A) "
                    "formülüyle tanımlanır.",
                    "A ve B bağımsız olaylarsa P(A∩B)=P(A)·P(B) eşitliği sağlanır.",
                    "Bayes teoremi: P(A|B)=P(B|A)·P(A)/P(B). Bu teorem, önsel "
                    "olasılığı yeni kanıtla güncellemeyi sağlar.",
                ),
            ),
            PageSpec(
                heading="3. Rassal Değişkenler",
                paragraphs=(
                    "Kesikli X rassal değişkeni için beklenen değer E(X)=Σ x·P(X=x); "
                    "sürekli durumda E(X)=∫ x·f(x) dx olarak hesaplanır.",
                    "Varyans Var(X)=E[(X−E(X))^2]=E(X^2)−[E(X)]^2 eşitliğiyle "
                    "tanımlanır. Standart sapma varyansın kareköküdür.",
                    "Dönüşüm özellikleri: E(aX+b)=a·E(X)+b ve Var(aX+b)=a^2·Var(X).",
                ),
            ),
            PageSpec(
                heading="4. Normal Dağılım ve Merkezi Limit Teoremi",
                paragraphs=(
                    "Normal dağılım, ortalama μ ve standart sapma σ ile gösterilir: "
                    "X~N(μ,σ^2). Olasılık hesabı için z=(x−μ)/σ standartlaştırması "
                    "kullanılır.",
                    "Ampirik kural: μ±σ aralığı yaklaşık %68, μ±2σ aralığı %95, "
                    "μ±3σ aralığı %99.7 olasılık içerir.",
                    "Merkezi limit teoremi, yeterince büyük örneklemde örneklem "
                    "ortalamasının dağılımının normale yaklaştığını söyler.",
                ),
            ),
        ),
    ),
)


def page_text(document: DocumentSpec, page_number: int) -> str:
    """1 tabanlı sayfa numarası için düz metin üretir (testler ve PDF üretimi)."""
    page = document.pages[page_number - 1]
    return "\n\n".join((page.heading, *page.paragraphs))


def all_pages() -> list[tuple[DocumentSpec, int, str]]:
    """Tüm belgeler için ``(belge, sayfa_no, metin)`` üçlüleri."""
    return [
        (document, index, page_text(document, index))
        for document in DOCUMENTS
        for index in range(1, len(document.pages) + 1)
    ]
