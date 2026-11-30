"""Belge (``/api/courses/{id}/documents``, ``/api/documents``) uçlarının testleri.

PDF hattı ve embedding'ler sahtedir; yalnızca HTTP sözleşmesi, mükerrer denetimi,
SSE çerçevesi ve silme temizliği doğrulanır.
"""

from __future__ import annotations

from types import SimpleNamespace


def _pdf(tag: str) -> bytes:
    """Her test için benzersiz PDF içeriği (SHA-256 mükerrer denetimini aşmak için)."""
    return b"%PDF-1.4\n%" + tag.encode() + b"\n"


def _course(api: SimpleNamespace, name: str = "Fizik") -> str:
    response = api.client.post("/api/courses", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(api: SimpleNamespace, course_id: str, files: list[tuple[str, bytes]]):
    return api.client.post(
        f"/api/courses/{course_id}/documents",
        files=[("files", (name, data, "application/pdf")) for name, data in files],
    )


def test_upload_single_pdf_returns_pending_then_ready(api: SimpleNamespace) -> None:
    course_id = _course(api)
    response = _upload(api, course_id, [("turev.pdf", _pdf("turev"))])

    assert response.status_code == 202, response.text
    payload = response.json()
    assert len(payload) == 1
    document = payload[0]
    assert document["course_id"] == course_id
    assert document["file_name"] == "turev.pdf"
    assert document["status"] == "pending"

    fetched = api.client.get(f"/api/documents/{document['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "ready"
    assert fetched.json()["chunk_count"] == 4

    listed = api.client.get(f"/api/courses/{course_id}/documents")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [document["id"]]


def test_upload_multiple_pdfs_in_one_request(api: SimpleNamespace) -> None:
    course_id = _course(api)
    response = _upload(api, course_id, [("a.pdf", _pdf("coklu-a")), ("b.pdf", _pdf("coklu-b"))])
    assert response.status_code == 202, response.text
    names = {item["file_name"] for item in response.json()}
    assert names == {"a.pdf", "b.pdf"}


def test_upload_rejects_duplicate_hash(api: SimpleNamespace) -> None:
    course_id = _course(api)
    data = _pdf("mukerrer")
    assert _upload(api, course_id, [("not.pdf", data)]).status_code == 202

    duplicate = _upload(api, course_id, [("not-kopya.pdf", data)])
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"


def test_upload_rejects_duplicate_in_same_request(api: SimpleNamespace) -> None:
    course_id = _course(api)
    data = _pdf("ayni-istek")
    response = _upload(api, course_id, [("a.pdf", data), ("b.pdf", data)])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_failed_document_can_be_reuploaded_but_ready_still_conflicts(
    api: SimpleNamespace,
) -> None:
    """FAILED kayıt aynı hash ile yeniden yüklenebilir; READY kayıt 409 verir."""
    course_id = _course(api)
    failing = b"%PDF-1.4\n%FAIL-INGEST\n"

    first = _upload(api, course_id, [("bozuk.pdf", failing)])
    assert first.status_code == 202, first.text
    failed_document = first.json()[0]
    assert failed_document["status"] == "pending"

    fetched = api.client.get(f"/api/documents/{failed_document['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "failed"

    # Başarısız kaydın diskte kalmış parçası da temizlenmeli.
    leftover = api.settings.upload_dir / course_id / f"{failed_document['id']}.pdf"
    leftover.parent.mkdir(parents=True, exist_ok=True)
    leftover.write_bytes(failing)

    retry = _upload(api, course_id, [("bozuk.pdf", failing)])
    assert retry.status_code == 202, retry.text
    retried = retry.json()[0]
    assert retried["id"] != failed_document["id"]
    assert not leftover.exists()
    assert api.client.get(f"/api/documents/{failed_document['id']}").status_code == 404
    listed = api.client.get(f"/api/courses/{course_id}/documents").json()
    assert [item["id"] for item in listed] == [retried["id"]]

    # READY belge ise hâlâ mükerrer sayılır.
    ready_data = _pdf("hazir-tekrar")
    assert _upload(api, course_id, [("hazir.pdf", ready_data)]).status_code == 202
    duplicate = _upload(api, course_id, [("hazir-kopya.pdf", ready_data)])
    assert duplicate.status_code == 409
    error = duplicate.json()["error"]
    assert error["code"] == "conflict"
    assert error["details"]["status"] == "ready"


def test_upload_rejects_non_pdf(api: SimpleNamespace) -> None:
    course_id = _course(api)
    response = api.client.post(
        f"/api/courses/{course_id}/documents",
        files=[("files", ("notlar.txt", b"merhaba", "text/plain"))],
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_upload_unknown_course_returns_404(api: SimpleNamespace) -> None:
    response = _upload(api, "yok", [("a.pdf", _pdf("yok"))])
    assert response.status_code == 404


def test_status_stream_replays_terminal_event(api: SimpleNamespace, parse_sse) -> None:
    course_id = _course(api)
    document = _upload(api, course_id, [("akis.pdf", _pdf("akis"))]).json()[0]

    response = api.client.get(f"/api/documents/{document['id']}/status")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    assert events, response.text
    name, payload = events[-1]
    assert name == "progress"
    assert payload["status"] == "ready"
    assert payload["document_id"] == document["id"]


def test_upload_rejects_oversized_pdf_while_reading(
    api: SimpleNamespace, monkeypatch
) -> None:
    """1 MB'lık parçalarla okunurken sınır aşılınca 413 döner (tamamı RAM'e alınmaz)."""
    course_id = _course(api)
    monkeypatch.setattr(api.settings, "pdf_max_mb", 1)
    oversized = b"%PDF-1.4\n%" + b"x" * (1024 * 1024 + 16)

    response = _upload(api, course_id, [("buyuk.pdf", oversized)])

    assert response.status_code == 413, response.text
    error = response.json()["error"]
    assert error["code"] == "payload_too_large"
    assert error["details"]["limit_bytes"] == 1024 * 1024


def test_status_stream_unknown_document_returns_404(api: SimpleNamespace) -> None:
    response = api.client.get("/api/documents/yok/status")
    assert response.status_code == 404


def test_delete_document_cleans_index_and_cache(api: SimpleNamespace) -> None:
    course_id = _course(api)
    data = _pdf("sil")
    document = _upload(api, course_id, [("sil.pdf", data)]).json()[0]

    folder = api.settings.upload_dir / course_id
    folder.mkdir(parents=True, exist_ok=True)
    stored = folder / f"{document['id']}.pdf"
    stored.write_bytes(data)

    api.vector_store.deleted.clear()
    response = api.client.delete(f"/api/documents/{document['id']}")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "document_id": document["id"],
        "course_id": course_id,
        "removed_chunks": 0,
    }
    assert document["id"] in api.vector_store.deleted
    assert course_id in api.bm25.invalidated
    assert not stored.exists()
    assert api.hub.active_documents == 0
    assert api.client.get(f"/api/documents/{document['id']}").status_code == 404


def test_list_documents_unknown_course_returns_404(api: SimpleNamespace) -> None:
    response = api.client.get("/api/courses/yok/documents")
    assert response.status_code == 404
