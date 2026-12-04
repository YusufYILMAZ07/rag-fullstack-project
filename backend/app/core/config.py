"""Uygulama yapılandırması — tek kaynak.

Tüm ayarlar `.env` dosyasından veya ortam değişkenlerinden (`APP_` öneki) okunur.
Varsayılanlar 8 GB M1 MacBook Air'de %100 offline çalışacak şekilde seçilmiştir:

* LLM: Ollama üzerinden ``qwen2.5:3b`` (``num_ctx=4096``), 16 GB+ için ``qwen2.5:7b``
* Embedding: Ollama üzerinden ``bge-m3`` (1024 boyut)
* Vektör deposu: kalıcı ``ChromaDB`` + ``BM25`` (hibrit, RRF)
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# .../backend/app/core/config.py -> backend/  ve  proje kökü
BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BACKEND_DIR.parent

#: Desteklenen bulut sağlayıcıları. ``custom`` OpenAI uyumlu herhangi bir uç demektir
#: (OpenRouter, Together, yerel vLLM/LM Studio proxy'si ...).
CLOUD_PROVIDERS: frozenset[str] = frozenset({"gemini", "groq", "openai", "custom"})

#: Sağlayıcı başına varsayılan model (``APP_CLOUD_MODEL`` ile geçersiz kılınır).
CLOUD_DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-2.5-flash",
    "groq": "llama-3.3-70b-versatile",
    "openai": "gpt-4o-mini",
}

#: Sağlayıcı başına varsayılan taban adres (``APP_CLOUD_BASE_URL`` ile değiştirilir).
CLOUD_DEFAULT_BASE_URLS: dict[str, str] = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "groq": "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
}


class Settings(BaseSettings):
    """Doğrulanmış uygulama ayarları."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        env_prefix="APP_",
        case_sensitive=False,
        extra="ignore",
    )

    # ---------------------------------------------------------------- genel
    app_name: str = "Offline Ders Notu"
    app_version: str = "0.1.0"
    log_level: str = "INFO"
    api_prefix: str = "/api"
    data_dir: Path = PROJECT_DIR / "data"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    #: Yerel istemciler (Flutter masaüstü/mobil, farklı portlar) için ek CORS kuralı.
    #: Boş bırakılırsa yalnızca ``cors_origins`` listesi geçerli olur.
    cors_origin_regex: str = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"

    # ------------------------------------------------------ Ollama / yerel LLM
    ollama_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen2.5:3b"
    llm_num_ctx: int = Field(default=4096, ge=512)
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    #: 8 GB bellekte aynı anda tek üretim güvenli sınırdır.
    llm_max_concurrency: int = Field(default=1, ge=1, le=8)
    llm_request_timeout: float = Field(default=600.0, gt=0)
    #: 8 GB cihazda bellek baskısını önlemek için model kısa süre bellekte tutulur.
    llm_keep_alive: str = "2m"
    llm_preload_on_start: bool = False

    # ------------------------------------------------- hibrit LLM (bulut/offline)
    #: ``smart``   → karmaşıklığa göre yönlendirme: kısa soru-cevap yerel,
    #:               uzun not/Feynman/quiz sentezi bulut (hata varsa yerele düşer)
    #: ``auto``  → bulut yapılandırılmışsa bulut, hata/limit durumunda offline
    #: ``cloud`` → yalnızca bulut (anahtar yoksa anlaşılır hata)
    #: ``offline`` → yalnızca Ollama (dış istek yok, %100 offline garanti)
    llm_mode: Literal["smart", "auto", "cloud", "offline"] = "auto"
    #: ``smart`` modda yerel modelde kalan isteklerin en büyük giriş uzunluğu
    #: (karakter). Daha uzun girişler bağlam sentezi sayılır ve buluta gider.
    smart_local_max_chars: int = Field(default=3500, ge=200)
    cloud_provider: str = "gemini"
    #: API anahtarı hiçbir günlükte/yanıtta görünmez; yalnızca maskeli özeti döner.
    cloud_api_key: str = ""
    #: Boş bırakılırsa sağlayıcının varsayılan modeli kullanılır.
    cloud_model: str = ""
    #: OpenAI uyumlu uçlar için zorunlu; diğerlerinde varsayılan adres kullanılır.
    cloud_base_url: str = ""
    cloud_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    #: Bulut tercih edilirken uzun PDF'ler tek geçişte işlenebilir (bağlam geniş).
    cloud_note_single_pass_chars: int = Field(default=55000, ge=1000)

    # ------------------------------------------------------- yerel embedding
    embedding_model: str = "bge-m3"
    embedding_dim: int = Field(default=1024, ge=64)
    embedding_batch_size: int = Field(default=16, ge=1, le=128)
    embedding_timeout: float = Field(default=180.0, gt=0)
    #: Embedding modeli her istekten sonra 30 sn içinde bellekten boşaltılır.
    embed_keep_alive: str = "30s"

    # ------------------------------------------------------------- PDF / OCR
    ocr_enabled: bool = True
    #: Sayfada bundan az metin varsa sayfa "taranmış" kabul edilip OCR denenir.
    ocr_min_page_chars: int = Field(default=60, ge=0)
    ocr_dpi: int = Field(default=150, ge=72, le=600)
    #: OCR satırlarının kabul edilmesi için gereken en düşük güven (0-1).
    #: Düşük değer gürültüyü, yüksek değer gerçek metni kaybettirir.
    ocr_min_confidence: float = Field(default=0.35, ge=0.0, le=1.0)
    #: 0 = sınırsız (güvenlik valfi). Varsayılan: ilk 40 sayfa OCR'lanır.
    ocr_max_pages: int = Field(default=40, ge=0)
    pdf_max_mb: int = Field(default=50, ge=1)
    #: Sayfaların bu oranında tekrar eden satırlar (üstbilgi/altbilgi) temizlenir.
    pdf_repeat_line_threshold: float = Field(default=0.6, gt=0, le=1)
    #: İndekslemeye alınmayacak kadar kısa sayfalar (ör. sadece sayfa numarası).
    pdf_min_page_chars_for_index: int = Field(default=25, ge=0)

    # -------------------------------------------------------------- parçalama
    chunk_size: int = Field(default=900, ge=200)
    chunk_overlap: int = Field(default=180, ge=0)

    # ------------------------------------------------------------ ChromaDB
    chroma_collection: str = "course_chunks"

    # ---------------------------------------------- getirim (hybrid search)
    retrieval_vector_k: int = Field(default=24, ge=1)
    retrieval_bm25_k: int = Field(default=24, ge=1)
    retrieval_top_k: int = Field(default=6, ge=1)
    rrf_k: int = Field(default=60, ge=1)
    chat_max_context_chars: int = Field(default=8000, ge=1000)
    chat_history_messages: int = Field(default=6, ge=0)

    # ---------------------------------------------- not üretimi (map-reduce)
    note_map_input_chars: int = Field(default=3200, ge=500)
    note_reduce_input_chars: int = Field(default=6000, ge=1000)
    note_single_pass_chars: int = Field(default=9000, ge=1000)
    note_max_map_units: int = Field(default=80, ge=1)
    #: Çevrimdışı (yerel) üretimde güvenlik valfi: 420 sayfalık bir kitapta
    #: 150+ ardışık map çağrısı yerine en fazla bu kadar bölüm özetlenir.
    #: Birim metni deterministik olarak ``note_map_input_chars`` bütçesine
    #: sığdırıldığı için LLM çağrı sayısı gerçekten sınırlı kalır.
    offline_note_max_map_units: int = Field(default=12, ge=1)

    # -------------------------------------------------------- dışa aktarma
    export_font_path: str | None = None

    # ------------------------------------------------------------ doğrulama
    @model_validator(mode="after")
    def _check_consistency(self) -> Settings:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("APP_CHUNK_OVERLAP, APP_CHUNK_SIZE değerinden küçük olmalıdır")
        if not self.api_prefix.startswith("/"):
            raise ValueError("APP_API_PREFIX '/' ile başlamalıdır")
        normalized = self.cloud_provider.strip().lower()
        if normalized != self.cloud_provider:
            self.cloud_provider = normalized
        return self

    # ------------------------------------------------------------ türetilmiş
    @property
    def ollama_url(self) -> str:
        return self.ollama_base_url.rstrip("/")

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def bm25_dir(self) -> Path:
        return self.data_dir / "bm25"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def llm_settings_path(self) -> Path:
        """Çalışma zamanında kaydedilen LLM ayarları (API anahtarı git'e girmez)."""
        return self.data_dir / "llm_settings.json"

    @property
    def cloud_enabled(self) -> bool:
        """Bulut LLM kullanılabilir mi (mod + anahtar + sağlayıcı uygun mu)."""
        if self.llm_mode == "offline":
            return False
        if self.cloud_provider not in CLOUD_PROVIDERS:
            return False
        if not self.cloud_api_key.strip():
            return False
        return self.cloud_provider != "custom" or bool(self.cloud_base_url.strip())

    @property
    def cloud_model_name(self) -> str:
        """Sağlayıcı varsayılanını uygulayarak etkin bulut modeli."""
        return self.cloud_model.strip() or CLOUD_DEFAULT_MODELS.get(self.cloud_provider, "")

    @property
    def cloud_url(self) -> str:
        """Etkin bulut taban adresi (sondaki ``/`` atılır)."""
        base = self.cloud_base_url.strip() or CLOUD_DEFAULT_BASE_URLS.get(self.cloud_provider, "")
        return base.rstrip("/")

    @property
    def offline_only(self) -> bool:
        """Dış ağa hiç çıkılmayacak mı (bulut devre dışı)."""
        return not self.cloud_enabled

    @property
    def sqlite_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.db_path}"

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        return origins or ["*"]

    def ensure_dirs(self) -> None:
        """Çalışma zamanı klasörlerini oluşturur (idempotent)."""
        for path in (self.data_dir, self.upload_dir, self.chroma_dir, self.bm25_dir):
            path.mkdir(parents=True, exist_ok=True)

    def update_llm_settings(self, **changes: object) -> None:
        """Çalışma zamanı LLM ayarlarını (doğrulanmış) bu örneğe uygular."""
        for key, value in changes.items():
            if not hasattr(self, key):
                raise AttributeError(key)
            object.__setattr__(self, key, value)

    def summary(self) -> dict[str, object]:
        """/health yanıtında gösterilen özet (sır içermez)."""
        return {
            "llm_model": self.llm_model,
            "llm_num_ctx": self.llm_num_ctx,
            "embedding_model": self.embedding_model,
            "embedding_dim": self.embedding_dim,
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "retrieval_top_k": self.retrieval_top_k,
            "ocr_enabled": self.ocr_enabled,
            "data_dir": str(self.data_dir),
            "llm_mode": self.llm_mode,
            "cloud_provider": self.cloud_provider,
            "cloud_model": self.cloud_model_name if self.cloud_enabled else "",
            "cloud_enabled": self.cloud_enabled,
            "offline_only": self.offline_only,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Süreç içinde tek örnek (testlerde ``reset_settings_cache`` ile temizlenir)."""
    return Settings()


def reset_settings_cache() -> None:
    """Testlerde ortam değişkenleri değiştikten sonra çağrılır."""
    get_settings.cache_clear()
