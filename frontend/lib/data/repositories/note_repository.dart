import 'dart:convert';

import 'package:drift/drift.dart';

import '../../core/network/api_exception.dart';
import '../local/app_database.dart';
import '../models.dart';
import '../remote/api_client.dart';

/// Ders notları: Map-Reduce SSE üretimi, offline okuma, md/pdf dışa aktarma.
class NoteRepository {
  NoteRepository({required AppDatabase db, required ApiClient api})
    : _db = db,
      _api = api;

  final AppDatabase _db;
  final ApiClient _api;

  Stream<List<Note>> watchNotes(String courseId) => _db
      .watchNotes(courseId: courseId)
      .map((rows) => rows.map(_toModel).toList(growable: false));

  /// Tam Markdown içeren yerel not (çevrimdışı okuma).
  Future<Note?> localNote(String noteId) async {
    final row = await _db.noteById(noteId);
    return row == null ? null : _toModel(row);
  }

  /// Sunucu özetlerini çeker, her notun Markdown gövdesini yerelde saklar.
  Future<void> refresh(String courseId) async {
    final summaries = await _api.listNotes(courseId: courseId);
    final stored = <LocalNotesCompanion>[];
    for (final summary in summaries.take(25)) {
      try {
        final detail = await _api.getNote(summary.id);
        stored.add(_companion(detail));
      } on ApiException {
        // Tek not alınamazsa yerel kopya korunur.
        continue;
      }
    }
    if (stored.isNotEmpty) {
      await _db.upsertNotes(stored);
    }
  }

  /// `stage` → `token`* → `done` | `error` akışını tipli olaylara çevirir.
  Stream<NoteStreamEvent> generateStream(NoteStreamRequest request) async* {
    await for (final event in _api.noteStream(request)) {
      final payload = event.json;
      if (payload == null) {
        continue;
      }
      switch (event.event) {
        case 'stage':
          yield NoteStageEvent.fromJson(payload);
        case 'token':
          yield NoteTokenEvent((payload['text'] ?? '').toString());
        case 'done':
          final done = NoteDoneEvent.fromJson(payload);
          final note = done.note;
          if (note != null) {
            await _db.upsertNotes([_companion(note)]);
          }
          yield done;
        case 'error':
          yield NoteErrorEvent(
            (payload['message'] ?? 'Ders notu üretilemedi.').toString(),
          );
      }
    }
  }

  Future<void> delete(Note note) async {
    await _api.deleteNote(note.id);
    await _db.deleteNoteLocal(note.id);
  }

  /// `.md`/`.pdf` indirir. Sunucu kapalıysa Markdown yerel kopyadan üretilir.
  Future<ExportFile> export(Note note, String format) async {
    try {
      return await _api.exportNote(note.id, format: format);
    } on ApiException catch (error) {
      if (!error.isNetworkError || format != 'md') {
        rethrow;
      }
      final local = await _db.noteById(note.id);
      final markdown = local?.markdown ?? note.markdown;
      return ExportFile(
        filename: '${_slug(note.title)}.md',
        bytes: Uint8List.fromList(utf8.encode(markdown)),
        mimeType: 'text/markdown; charset=utf-8',
      );
    }
  }

  Note _toModel(LocalNote row) => Note(
    id: row.id,
    courseId: row.courseId,
    title: row.title,
    format: row.style,
    focus: row.focus,
    markdown: row.markdown,
    createdAt: row.createdAt,
  );

  LocalNotesCompanion _companion(Note note) => LocalNotesCompanion.insert(
    id: note.id,
    courseId: note.courseId,
    title: note.title,
    style: note.format,
    focus: note.focus,
    markdown: Value(note.markdown),
    createdAt: note.createdAt,
  );

  static String _slug(String title) {
    final normalized = title
        .toLowerCase()
        .replaceAll(RegExp(r'[ıİ]'), 'i')
        .replaceAll(RegExp(r'[şŞ]'), 's')
        .replaceAll(RegExp(r'[ğĞ]'), 'g')
        .replaceAll(RegExp(r'[üÜ]'), 'u')
        .replaceAll(RegExp(r'[öÖ]'), 'o')
        .replaceAll(RegExp(r'[çÇ]'), 'c')
        .replaceAll(RegExp(r'[^a-z0-9]+'), '-')
        .replaceAll(RegExp(r'^-+|-+$'), '');
    return normalized.isEmpty ? 'ders-notu' : normalized;
  }
}
