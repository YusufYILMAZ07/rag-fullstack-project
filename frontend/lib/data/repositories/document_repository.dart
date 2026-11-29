import 'package:drift/drift.dart';

import '../local/app_database.dart';
import '../models.dart';
import '../remote/api_client.dart';

/// PDF belgeleri: yükleme, silme ve canlı indeksleme akışı.
class DocumentRepository {
  DocumentRepository({required AppDatabase db, required ApiClient api})
    : _db = db,
      _api = api;

  final AppDatabase _db;
  final ApiClient _api;

  Stream<List<PdfDocument>> watchDocuments(String courseId) =>
      _db.watchDocuments(courseId).map(
        (rows) => rows.map(_toModel).toList(growable: false),
      );

  Future<void> refresh(String courseId) async {
    final documents = await _api.listDocuments(courseId);
    await _db.replaceDocuments(courseId, [
      for (final document in documents) _companion(document),
    ]);
  }

  /// Çoklu PDF yükler; 409 mükerrer hatası [ApiException.isConflict] olarak döner.
  Future<List<PdfDocument>> upload(
    String courseId,
    List<String> filePaths,
  ) async {
    final documents = await _api.uploadDocuments(
      courseId,
      filePaths: filePaths,
    );
    for (final document in documents) {
      await _db.upsertDocument(_companion(document));
    }
    return documents;
  }

  Future<void> delete(PdfDocument document) async {
    await _api.deleteDocument(document.id);
    await _db.deleteDocumentLocal(document.id);
  }

  /// Belgenin SSE ilerleme akışı; her olayı yerel duruma da yazar.
  Stream<DocumentProgress> monitor(String documentId) async* {
    await for (final event in _api.documentStatusStream(documentId)) {
      final payload = event.json;
      if (payload == null) {
        continue;
      }
      final progress = DocumentProgress.fromJson(payload);
      await _db.updateDocumentProgress(
        documentId: documentId,
        status: progress.status,
        errorMessage: progress.status == DocumentStatuses.failed
            ? progress.message
            : null,
        clearError: progress.status != DocumentStatuses.failed,
      );
      yield progress;
      if (progress.isTerminal) {
        return;
      }
    }
  }

  PdfDocument _toModel(LocalDocument row) => PdfDocument(
    id: row.id,
    courseId: row.courseId,
    fileName: row.filename,
    status: row.status,
    pageCount: row.pageCount,
    chunkCount: row.chunkCount,
    ocrPages: row.ocrPages,
    errorMessage: row.errorMessage,
    createdAt: row.createdAt,
  );

  LocalDocumentsCompanion _companion(PdfDocument document) =>
      LocalDocumentsCompanion.insert(
        id: document.id,
        courseId: document.courseId,
        filename: document.fileName,
        status: Value(document.status),
        pageCount: Value(document.pageCount),
        chunkCount: Value(document.chunkCount),
        ocrPages: Value(document.ocrPages),
        errorMessage: Value(document.errorMessage),
        createdAt: document.createdAt,
      );
}
