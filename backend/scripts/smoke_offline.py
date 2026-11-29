#!/usr/bin/env python3
"""Uçtan uca offline duman testi.

Akış: PDF üret → ders oluştur → indeksle (PyMuPDF + bge-m3 + ChromaDB + BM25) →
hibrit getirim → kaynak atıfları → Markdown/PDF dışa aktarma → (isteğe bağlı)
yerel LLM ile atıflı yanıt ve SSE akışı.

Kullanım::

    cd backend
    .venv/bin/python scripts/smoke_offline.py
    .venv/bin/python scripts/smoke_offline.py --with-llm
    APP_LLM_MODEL=llama3 .venv/bin/python scripts/smoke_offline.py --with-llm

Geçici veri klasörü kullanılır; ``--keep`` verilmezse çıkışta temizlenir.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    str(BACKEND_DIR / "app" / "assets" / "fonts" / "DejaVuSans.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]

PAGES: list[tuple[str, str]] = [
    (
        "1. Türev",
        "Bir f(x) fonksiyonunun x=a noktasındaki türevi, fonksiyonun o noktadaki anlık "
        "değişim hızını verir. Türev tanımı limit ile yazılır: "
        "f'(a) = lim(h->0) (f(a+h)-f(a))/h. Zincir kuralı, bileşke fonksiyonların "
        "türevini almayı sağlar ve iç fonksiyonun türeviyle çarpılır.",
    ),
    (
        "2. İntegral",
        "Belirli integral, eğri altında kalan alanı hesaplar ve Riemann toplamlarının "
        "limitidir. Analizin temel teoremi türev ile integral arasındaki ilişkiyi kurar: "
        "integral_a^b f(x) dx = F(b) - F(a). Belirsiz integral ise ters türevi ifade eder.",
    ),
    (
        "3. Lineer Cebir Bağlantısı",
        "Türev ve integral operatörleri lineer dönüşümlerdir; bu nedenle matris "
        "gösterimleriyle ifade edilebilirler. Özdeğer ve özvektör kavramları bu "
        "operatörlerin davranışını açıklar. Determinant, dönüşümün hacim etkisini ölçer.",
    ),
]

NOTE_MARKDOWN = """# Türev ve İntegral Özeti

Türev, bir fonksiyonun anlık değişim hızıdır; integral ise birikimi (alanı) hesaplar.

## Temel Kavramlar

- **Türev**: $f'(a) = \\lim_{h \\to 0} \\frac{f(a+h)-f(a)}{h}$
- **Zincir kuralı**: bileşke fonksiyonların türevini alır
- **Belirli integral**: eğri altındaki alanı verir

| Kavram | Açıklama |
|---|---|
| Türev | Değişim hızı |
| İntegral | Birikim / alan |

> Kaynak: [Lineer Cebir Ders Notu.pdf, s. 1]
"""


def _safe(text: str, unicode_font: bool) -> str:
    """Unicode font yoksa Latin-1 dışı karakterleri sadeleştirir."""
    if unicode_font:
        return text
    table = str.maketrans({"ü": "u", "ö": "o", "ç": "c", "ş": "s", "ğ": "g",
                           "ı": "i", "İ": "I", "∫": "S", "≈": "~", "→": "->",
                           "’": "'", "“": '"', "”": '"', "—": "-"})
    return text.translate(table).encode("latin-1", "replace").decode("latin-1")


def build_pdf(path: Path) -> None:
    import pymupdf

    font_file = next((candidate for candidate in FONT_CANDIDATES if Path(candidate).exists()), None)
    document = pymupdf.open()
    for heading, body in PAGES:
        page = document.new_page()
        kwargs: dict[str, Any] = {}
        if font_file:
            page.insert_font(fontname="F0", fontfile=font_file)
            kwargs["fontname"] = "F0"

        page.insert_text((60, 70), _safe("LINEER CEBIR DERS NOTU", bool(font_file)),
                         fontsize=9, **kwargs)
        page.insert_text((60, 110), _safe(heading, bool(font_file)), fontsize=16, **kwargs)
        page.insert_textbox(
            pymupdf.Rect(60, 130, 540, 420), _safe(body, bool(font_file)),
            fontsize=11, **kwargs,
        )
        page.insert_text((520, 800), str(page.number + 1), fontsize=9, **kwargs)

    document.set_metadata({"title": "Lineer Cebir Ders Notu", "author": "Duman Testi"})
    document.save(str(path))
    document.close()


async def run(*, with_llm: bool, keep: bool) -> int:
    tmp = Path(tempfile.mkdtemp(prefix="odn-smoke-"))
    os.environ["APP_DATA_DIR"] = str(tmp / "data")
    os.environ.setdefault("APP_LOG_LEVEL", "WARNING")
    print(f"Geçici veri klasörü: {tmp}")

    from app.core.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    settings.ensure_dirs()

    from app.core.errors import ConflictError, UpstreamError
    from app.core.http import close_http_client
    from app.db.models import Course
    from app.db.session import dispose_db, get_session_factory, init_db
    from app.deps import (
        get_export_service,
        get_ingest_service,
        get_llm,
        get_qa_service,
        reset_services,
    )

    await init_db()
    pdf_path = tmp / "lineer-cebir-ders-notu.pdf"
    build_pdf(pdf_path)
    print(f"✓ PDF üretildi: {pdf_path.name} ({pdf_path.stat().st_size} B)")

    try:
        async with get_session_factory()() as session:
            course = Course(name="Lineer Cebir", description="Duman testi")
            session.add(course)
            await session.commit()
            await session.refresh(course)
            print(f"✓ Ders oluşturuldu: {course.name} ({course.id[:8]}…)")

            async def progress(payload: dict[str, Any]) -> None:
                print(f"    · {payload.get('stage')!s:<10} {payload.get('message')}")

            ingest = get_ingest_service()
            report = await ingest.ingest(
                session,
                course_id=course.id,
                file_name=pdf_path.name,
                data=pdf_path.read_bytes(),
                on_progress=progress,
            )
            print(
                f"✓ İndeksleme: {report.page_count} sayfa · {report.chunk_count} parça · "
                f"hash={report.file_hash[:12]}… · {report.duration_ms} ms"
            )
            if report.warnings:
                print("  uyarılar: " + "; ".join(report.warnings))

            duplicate_rejected = False
            try:
                await ingest.ingest(
                    session,
                    course_id=course.id,
                    file_name=pdf_path.name,
                    data=pdf_path.read_bytes(),
                )
            except ConflictError as exc:
                duplicate_rejected = True
                print(f"✓ Mükerrer PDF engellendi: {exc.message}")
            print(f"  (mükerrer koruması çalıştı: {duplicate_rejected})")

            qa = get_qa_service()
            chunks = await qa.retrieve(
                "Türev tanımı ve zincir kuralı", course_id=course.id, top_k=4
            )
            if not chunks:
                print("✗ Getirim boş döndü", file=sys.stderr)
                return 1

            top = chunks[0]
            print(
                f"✓ Hibrit getirim: {len(chunks)} parça · en iyi: {top.file_name} "
                f"s.{top.page_number} (rrf={top.fused_score:.5f})"
            )
            print(
                "✓ Atıflar: "
                + ", ".join(citation.label for citation in qa.build_citations(chunks))
            )

            export = get_export_service()
            markdown_file = export.to_markdown(
                title="Türev ve İntegral Özeti", markdown=NOTE_MARKDOWN
            )
            pdf_file = export.to_pdf(title="Türev ve İntegral Özeti", markdown=NOTE_MARKDOWN)
            print(
                f"✓ Dışa aktarma: {markdown_file.filename} ({len(markdown_file.content)} B) · "
                f"{pdf_file.filename} ({len(pdf_file.content)} B)"
            )

            if with_llm:
                llm = get_llm()
                try:
                    await llm.ensure_ready()
                except UpstreamError as exc:
                    print(f"⚠ LLM hazır değil, LLM adımı atlandı: {exc.message}")
                else:
                    started = time.perf_counter()
                    answer = await qa.answer(
                        question="Türev tanımı nedir ve zincir kuralı ne işe yarar?",
                        course_id=course.id,
                        top_k=4,
                    )
                    elapsed = time.perf_counter() - started
                    print(
                        f"✓ LLM yanıtı ({elapsed:.1f}s, model={answer.model}, "
                        f"grounded={answer.grounded}):\n{answer.answer[:600]}"
                    )
                    print("  atıflar: " + ", ".join(c.label for c in answer.citations))

                    tokens: list[str] = []
                    async for event in qa.stream_answer(
                        question="İntegral neyi hesaplar?", course_id=course.id, top_k=3
                    ):
                        if event["event"] == "token":
                            tokens.append(str(event["data"].get("text", "")))
                        elif event["event"] == "error":
                            print(f"  ⚠ akış hatası: {event['data']}")
                    print(f"✓ SSE akışı: {len(tokens)} token · {''.join(tokens)[:120]!r}")
            else:
                print("ℹ LLM adımı atlandı (--with-llm ile çalıştırılabilir).")

        print("\nTüm offline duman testi adımları tamamlandı.")
        return 0
    finally:
        await dispose_db()
        reset_services()
        await close_http_client()
        if keep:
            print(f"Veri klasörü korundu: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline duman testi (PDF → RAG → export)")
    parser.add_argument(
        "--with-llm",
        action="store_true",
        help="Yerel modelle atıflı yanıt ve SSE akışı adımını da çalıştır.",
    )
    parser.add_argument(
        "--keep", action="store_true", help="Geçici veri klasörünü silme."
    )
    args = parser.parse_args()
    try:
        return asyncio.run(run(with_llm=args.with_llm, keep=args.keep))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
