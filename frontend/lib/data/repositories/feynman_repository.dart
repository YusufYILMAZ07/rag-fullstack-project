import 'dart:convert';

import 'package:drift/drift.dart';

import '../../core/network/api_exception.dart';
import '../local/app_database.dart';
import '../models.dart';
import '../remote/api_client.dart';

/// Feynman tekniğiyle aktif öğrenme: **puanlama sunucuda** yapılır (getirim +
/// bağlam zorunlu), geçmiş ise cihazda önbelleklenir ve çevrimdışı okunur.
class FeynmanRepository {
  FeynmanRepository({required AppDatabase db, required ApiClient api})
    : _db = db,
      _api = api;

  final AppDatabase _db;
  final ApiClient _api;

  Stream<List<FeynmanEvaluation>> watchHistory(String courseId) => _db
      .watchFeynmanSessions(courseId)
      .map((rows) => rows.map(_toEvaluation).toList(growable: false));

  /// Anlatımı sunucuda değerlendirir ve sonucu yerel geçmişe yazar.
  ///
  /// Çevrimdışıyken [ApiException] yükselir: puanlama getirim gerektirdiği
  /// için yerelde taklit edilmez.
  Future<FeynmanEvaluation> evaluate({
    required String courseId,
    required String topic,
    required String explanation,
    int? topK,
  }) async {
    final evaluation = await _api.evaluateFeynman(
      courseId: courseId,
      topic: topic,
      explanation: explanation,
      topK: topK,
    );
    if (evaluation.id.isNotEmpty) {
      await _db.upsertFeynmanSessions([_companion(evaluation)]);
    }
    return evaluation;
  }

  /// Sunucu geçmişini çeker; yerel kopyayı sunucudaki kayıtlarla eşitler.
  ///
  /// Sunucu geçmişi `limit` ile sınırlı olduğu için yalnızca dönen kimlikler
  /// tutulur, eskiler silinir (`prune`).
  Future<List<FeynmanEvaluation>> refresh(String courseId, {int limit = 50}) async {
    final rows = await _api.feynmanHistory(courseId, limit: limit);
    await _db.upsertFeynmanSessions([for (final row in rows) _companion(row)]);
    await _db.pruneFeynmanSessions(courseId, {
      for (final row in rows)
        if (row.id.isNotEmpty) row.id,
    });
    return rows;
  }

  /// Kaydı sunucudan siler; `404` (başka cihazda silinmiş) yerel kopyayı da
  /// düşürür, diğer hatalar kullanıcıya bildirilir.
  Future<void> delete(String sessionId) async {
    try {
      await _api.deleteFeynmanSession(sessionId);
    } on ApiException catch (error) {
      if (!error.isNotFound) {
        rethrow;
      }
    }
    await _db.deleteFeynmanSessionLocal(sessionId);
  }

  FeynmanEvaluation _toEvaluation(LocalFeynmanSession row) => FeynmanEvaluation(
    id: row.id,
    courseId: row.courseId,
    topic: row.topic,
    explanation: row.explanation,
    score: row.score,
    mastery: row.mastery,
    feedback: row.feedback,
    missingPoints: _decodeStrings(row.missingPointsJson),
    misconceptions: Misconception.listFrom(_decodeJson(row.misconceptionsJson)),
    followUpQuestion: row.followUpQuestion,
    citations: Citation.listFrom(_decodeJson(row.citationsJson)),
    retrievedChunks: row.retrievedChunks,
    model: row.model,
    engine: row.engine,
    provider: row.provider,
    fallbackUsed: row.fallbackUsed,
    fallbackReason: row.fallbackReason,
    latencyMs: row.latencyMs,
    createdAt: row.createdAt,
  );

  LocalFeynmanSessionsCompanion _companion(FeynmanEvaluation item) =>
      LocalFeynmanSessionsCompanion.insert(
        id: item.id,
        courseId: item.courseId,
        topic: item.topic,
        explanation: item.explanation,
        score: Value(item.score),
        mastery: Value(item.mastery),
        feedback: Value(item.feedback),
        missingPointsJson: Value(jsonEncode(item.missingPoints)),
        misconceptionsJson: Value(
          jsonEncode([for (final item in item.misconceptions) item.toJson()]),
        ),
        followUpQuestion: Value(item.followUpQuestion),
        citationsJson: Value(
          jsonEncode([for (final citation in item.citations) _citationJson(citation)]),
        ),
        retrievedChunks: Value(item.retrievedChunks),
        model: Value(item.model),
        engine: Value(item.engine),
        provider: Value(item.provider),
        fallbackUsed: Value(item.fallbackUsed),
        fallbackReason: Value(item.fallbackReason),
        latencyMs: Value(item.latencyMs),
        createdAt: item.createdAt,
      );

  static Map<String, dynamic> _citationJson(Citation citation) => {
    'doc_id': citation.docId,
    'file_name': citation.fileName,
    'page_number': citation.pageNumber,
    'chunk_id': citation.chunkId,
    'snippet': citation.snippet,
    'score': citation.score,
  };

  static Object? _decodeJson(String raw) {
    if (raw.isEmpty) {
      return const <Object>[];
    }
    try {
      return jsonDecode(raw);
    } on FormatException {
      return const <Object>[];
    }
  }

  static List<String> _decodeStrings(String raw) {
    final decoded = _decodeJson(raw);
    if (decoded is! List) {
      return const [];
    }
    return decoded
        .map((item) => item.toString())
        .where((item) => item.isNotEmpty)
        .toList(growable: false);
  }
}
