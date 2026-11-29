import 'dart:convert';

import 'package:drift/drift.dart';

import '../../core/network/api_exception.dart';
import '../local/app_database.dart';
import '../models.dart';
import '../remote/api_client.dart';

/// RAG sohbet: canlı SSE yanıtı + yerel geçmiş (offline okunabilir).
class ChatRepository {
  ChatRepository({required AppDatabase db, required ApiClient api})
    : _db = db,
      _api = api;

  final AppDatabase _db;
  final ApiClient _api;

  Stream<List<ChatTurn>> watchHistory(String courseId) =>
      _db.watchChat(courseId).map(
        (rows) => rows.map(_toModel).toList(growable: false),
      );

  /// Sunucu geçmişini çeker ve yerel önbelleği yeniler.
  Future<void> refresh(String courseId) async {
    final turns = await _api.chatHistory(courseId);
    await _db.replaceChatMessages(courseId, [
      for (final turn in turns) _companion(turn),
    ]);
  }

  /// Soruyu yerelde hemen gösterir, yanıtı SSE ile canlı akıtır.
  ///
  /// `done` olayında sunucu geçmişi yeniden çekilir; böylece atıflar ve
  /// kimlikler kalıcı olur. Çevrimdışıysa hata olayı yayınlanır ve geçici
  /// kullanıcı satırı silinir.
  Stream<ChatStreamEvent> askStream({
    required String courseId,
    required String question,
    String? sessionId,
  }) async* {
    final tempId = 'local-${DateTime.now().microsecondsSinceEpoch}';
    final startedAt = DateTime.now();
    var activeSession = sessionId ?? 'local';
    await _db.insertChatMessage(
      LocalChatMessagesCompanion.insert(
        id: tempId,
        courseId: courseId,
        sessionId: activeSession,
        role: 'user',
        content: question,
        createdAt: startedAt,
      ),
    );

    var answer = '';
    var citations = <Citation>[];
    var failed = false;
    try {
      await for (final event in _api.chatStream(
        courseId: courseId,
        question: question,
        sessionId: sessionId,
      )) {
        final payload = event.json;
        if (payload == null) {
          continue;
        }
        switch (event.event) {
          case 'meta':
            final meta = ChatMetaEvent.fromJson(payload);
            activeSession = meta.sessionId ?? activeSession;
            yield meta;
          case 'citations':
            final citationEvent = ChatCitationsEvent.fromJson(payload);
            citations = citationEvent.citations;
            yield citationEvent;
          case 'token':
            final text = (payload['text'] ?? '').toString();
            answer += text;
            yield ChatTokenEvent(text);
          case 'done':
            final done = ChatDoneEvent.fromJson(payload);
            if (done.sessionId.isNotEmpty) {
              activeSession = done.sessionId;
            }
            if (done.citations.isNotEmpty) {
              citations = done.citations;
            }
            yield done;
          case 'error':
            failed = true;
            await _db.deleteChatMessageLocal(tempId);
            yield ChatErrorEvent(
              (payload['message'] ?? 'Yanıt üretilemedi.').toString(),
            );
        }
      }
    } on ApiException catch (error) {
      failed = true;
      await _db.deleteChatMessageLocal(tempId);
      yield ChatErrorEvent(error.message);
    }

    if (failed) {
      return;
    }
    try {
      await refresh(courseId);
    } on ApiException {
      // Sunucu geçmişi alınamadıysa yanıtı yine de yerelde sakla.
      await _db.deleteChatMessageLocal(tempId);
      await _db.insertChatMessage(
        LocalChatMessagesCompanion.insert(
          id: tempId,
          courseId: courseId,
          sessionId: activeSession,
          role: 'user',
          content: question,
          createdAt: startedAt,
        ),
      );
      await _db.insertChatMessage(
        LocalChatMessagesCompanion.insert(
          id: 'local-a-${startedAt.microsecondsSinceEpoch}',
          courseId: courseId,
          sessionId: activeSession,
          role: 'assistant',
          content: answer,
          citationsJson: Value(jsonEncode([
            for (final citation in citations) _citationJson(citation),
          ])),
          createdAt: DateTime.now(),
        ),
      );
    }
  }

  /// Sunucu ve yerel geçmişi temizler; sunucu kapalıysa yalnızca yerel.
  Future<void> clear(String courseId) async {
    try {
      await _api.clearChatHistory(courseId);
    } on ApiException catch (error) {
      if (!error.isNetworkError) {
        rethrow;
      }
    }
    await _db.deleteChatLocal(courseId);
  }

  ChatTurn _toModel(LocalChatMessage row) => ChatTurn(
    id: row.id,
    courseId: row.courseId,
    sessionId: row.sessionId,
    role: row.role,
    content: row.content,
    citations: _decodeCitations(row.citationsJson),
    createdAt: row.createdAt,
  );

  LocalChatMessagesCompanion _companion(ChatTurn turn) =>
      LocalChatMessagesCompanion.insert(
        id: turn.id,
        courseId: turn.courseId,
        sessionId: turn.sessionId,
        role: turn.role,
        content: turn.content,
        citationsJson: Value(jsonEncode([
          for (final citation in turn.citations) _citationJson(citation),
        ])),
        createdAt: turn.createdAt,
      );

  static Map<String, dynamic> _citationJson(Citation citation) => {
    'doc_id': citation.docId,
    'file_name': citation.fileName,
    'page_number': citation.pageNumber,
    'chunk_id': citation.chunkId,
    'snippet': citation.snippet,
    'score': citation.score,
  };

  static List<Citation> _decodeCitations(String raw) {
    if (raw.isEmpty) {
      return const [];
    }
    try {
      final decoded = jsonDecode(raw);
      if (decoded is List) {
        return decoded
            .whereType<Map<String, dynamic>>()
            .map(Citation.fromJson)
            .toList(growable: false);
      }
    } on FormatException {
      return const [];
    }
    return const [];
  }
}
