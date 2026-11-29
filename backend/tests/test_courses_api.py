"""Ders (``/api/courses``) uçlarının sözleşme testleri.

Tüm testler sahte (mock) servislerle çalışır: Ollama, ChromaDB ve PDF/OCR hattı
gerekmez. Böylece testler CI'da da hızlı ve deterministik kalır.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.core.enums import DocumentStatus


def _pdf(tag: str) -> bytes:
    """Her test için benzersiz PDF içeriği (SHA-256 mükerrer denetimini aşmak için)."""
    return b"%PDF-1.4\n%" + tag.encode() + b"\n"


def _create_course(api: SimpleNamespace, name: str = "Lineer Cebir") -> dict:
    response = api.client.post("/api/courses", json={"name": name, "description": "Ders"})
    assert response.status_code == 201, response.text
    return response.json()


def _upload(api: SimpleNamespace, course_id: str, name: str, data: bytes):
    return api.client.post(
        f"/api/courses/{course_id}/documents",
        files=[("files", (name, data, "application/pdf"))],
    )


def test_course_crud_flow(api: SimpleNamespace) -> None:
    created = _create_course(api)
    assert created["name"] == "Lineer Cebir"
    assert created["description"] == "Ders"
    assert created["document_count"] == 0
    assert created["note_count"] == 0
    assert created["chunk_count"] == 0

    listing = api.client.get("/api/courses")
    assert listing.status_code == 200
    assert created["id"] in [course["id"] for course in listing.json()]

    patched = api.client.patch(
        f"/api/courses/{created['id']}", json={"name": "Soyut Cebir"}
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Soyut Cebir"

    fetched = api.client.get(f"/api/courses/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Soyut Cebir"

    deleted = api.client.delete(f"/api/courses/{created['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {
        "course_id": created["id"],
        "removed_documents": 0,
        "removed_chunks": 0,
    }
    assert api.bm25.invalidated == [created["id"]]

    missing = api.client.get(f"/api/courses/{created['id']}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_course_stats_reflect_documents(api: SimpleNamespace) -> None:
    course = _create_course(api)
    upload = _upload(api, course["id"], "analiz.pdf", _pdf("stats"))
    assert upload.status_code == 202, upload.text
    assert upload.json()[0]["status"] == DocumentStatus.PENDING.value

    document = api.client.get(f"/api/documents/{upload.json()[0]['id']}").json()
    assert document["status"] == DocumentStatus.READY.value

    detail = api.client.get(f"/api/courses/{course['id']}").json()
    assert detail["document_count"] == 1
    assert detail["chunk_count"] == 4


def test_course_delete_purges_vectors_files_and_rows(api: SimpleNamespace) -> None:
    course = _create_course(api)
    assert _upload(api, course["id"], "bir.pdf", _pdf("sil-1")).status_code == 202
    assert _upload(api, course["id"], "iki.pdf", _pdf("sil-2")).status_code == 202

    folder = api.settings.upload_dir / course["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "artik.pdf").write_bytes(b"%PDF-1.4")

    api.vector_store.course_chunks = 8
    response = api.client.delete(f"/api/courses/{course['id']}")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["removed_documents"] == 2
    assert payload["removed_chunks"] == 8
    assert api.vector_store.deleted == [course["id"]]
    assert api.bm25.invalidated == [course["id"]]
    assert not folder.exists()


def test_course_patch_clears_description_with_null(api: SimpleNamespace) -> None:
    """``description: null`` gönderildiğinde alan boşaltılır (DB sütunu NOT NULL)."""
    course = _create_course(api)
    assert course["description"] == "Ders"

    response = api.client.patch(f"/api/courses/{course['id']}", json={"description": None})

    assert response.status_code == 200, response.text
    assert response.json()["description"] == ""
    assert response.json()["name"] == course["name"]


def test_unknown_course_paths_return_404(api: SimpleNamespace) -> None:
    assert api.client.get("/api/courses/yok").status_code == 404
    assert api.client.patch("/api/courses/yok", json={"name": "X"}).status_code == 404
    assert api.client.delete("/api/courses/yok").status_code == 404


def test_course_create_requires_name(api: SimpleNamespace) -> None:
    response = api.client.post("/api/courses", json={"name": ""})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
