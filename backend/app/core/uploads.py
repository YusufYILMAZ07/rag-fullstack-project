"""Yükleme yardımcıları — parçalı okuma ve boyut sınırı (``413``).

PDF yükleme (belgeler) ve çıkmış sınav PDF'i (sınav analizi) aynı politikayı
paylaşır: gövde 1 MB'lık parçalarla okunur, sınır aşıldığı **anda** istek
kesilir; böylece 50 MB'lık bir dosyanın tamamı RAM'e alınmaz.
"""

from __future__ import annotations

from fastapi import UploadFile

from .errors import PayloadTooLargeError

#: Gövde okuma parçası (1 MB).
READ_CHUNK_BYTES = 1024 * 1024


async def read_upload_limited(
    upload: UploadFile, *, limit_bytes: int, limit_mb: int
) -> bytes:
    """Yüklemeyi parça parça okur; boyut sınırı aşılırsa ``PayloadTooLargeError``.

    ``limit_bytes`` kesin sınırdır; ``limit_mb`` yalnızca kullanıcıya gösterilen
    mesajda kullanılır.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > limit_bytes:
            raise PayloadTooLargeError(
                f"PDF boyutu {limit_mb} MB sınırını aşıyor.",
                details={"limit_bytes": limit_bytes, "read_bytes": total},
            )
        chunks.append(chunk)
    return b"".join(chunks)
