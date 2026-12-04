import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../../core/config/app_config.dart';
import '../../core/network/api_exception.dart';
import '../../core/network/sse_client.dart';
import '../models.dart';

/// Backend'in tüm `/api` uçlarıyla konuşan HTTP istemcisi.
///
/// * JSON uçları [ApiException] ile anlaşılır Türkçe hata fırlatır.
/// * SSE uçları [SseClient] üzerinden ham olay akışı döndürür.
class ApiClient {
  ApiClient({required String baseUrl, http.Client? httpClient})
    : baseUrl = AppConfig.normalize(baseUrl),
      _http = httpClient ?? http.Client(),
      _ownsClient = httpClient == null {
    // JSON ve SSE aynı `http.Client` bağlantı havuzunu paylaşır: ikinci bir
    // soket/istemci açılmaz, kapanış tek yerden yönetilir.
    _sse = SseClient(httpClient: _http);
  }

  final String baseUrl;
  final http.Client _http;
  late final SseClient _sse;

  /// Dışarıdan istemci verildiyse sahibi çağırandır; biz kapatmayız.
  final bool _ownsClient;
  bool _closed = false;

  void close() {
    if (_closed) {
      return;
    }
    _closed = true;
    // `_sse` paylaşılan istemciyi kapatmaz; kapanış sahibi tarafından yapılır.
    _sse.close();
    if (_ownsClient) {
      _http.close();
    }
  }

  // -------------------------------------------------------------------------
  // Altyapı
  // -------------------------------------------------------------------------

  Uri _uri(String path, [Map<String, Object?>? query]) {
    final base = Uri.parse('$baseUrl$path');
    if (query == null || query.isEmpty) {
      return base;
    }
    final params = <String, String>{};
    query.forEach((key, value) {
      if (value == null) {
        return;
      }
      final text = value.toString();
      if (text.isNotEmpty) {
        params[key] = text;
      }
    });
    if (params.isEmpty) {
      return base;
    }
    return base.replace(queryParameters: params);
  }

  Future<Object?> _send(
    String method,
    String path, {
    Map<String, Object?>? query,
    Object? body,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final uri = _uri(path, query);
    final headers = <String, String>{'accept': 'application/json'};
    final encoded = body == null ? null : jsonEncode(body);
    if (encoded != null) {
      headers['content-type'] = 'application/json; charset=utf-8';
    }
    try {
      final response = switch (method) {
        'GET' => await _http.get(uri, headers: headers).timeout(timeout),
        'POST' =>
          await _http
              .post(uri, headers: headers, body: encoded)
              .timeout(timeout),
        'PATCH' =>
          await _http
              .patch(uri, headers: headers, body: encoded)
              .timeout(timeout),
        'PUT' =>
          await _http
              .put(uri, headers: headers, body: encoded)
              .timeout(timeout),
        'DELETE' => await _http.delete(uri, headers: headers).timeout(timeout),
        _ => throw ArgumentError('Desteklenmeyen HTTP metodu: $method'),
      };
      if (response.statusCode >= 400) {
        throw ApiException.fromHttp(
          response.statusCode,
          utf8.decode(response.bodyBytes, allowMalformed: true),
        );
      }
      if (response.bodyBytes.isEmpty) {
        return null;
      }
      return jsonDecode(utf8.decode(response.bodyBytes));
    } on ApiException {
      rethrow;
    } on TimeoutException {
      throw ApiException.network(
        'Sunucu ${timeout.inSeconds} saniye içinde yanıt vermedi.',
      );
    } on http.ClientException catch (error) {
      throw ApiException.network('Sunucuya bağlanılamadı: ${error.message}');
    } on FormatException {
      throw const ApiException('Sunucu geçersiz bir yanıt döndürdü.');
    }
  }

  Map<String, dynamic> _map(Object? value) {
    if (value is Map<String, dynamic>) {
      return value;
    }
    throw const ApiException('Sunucu beklenen JSON nesnesini döndürmedi.');
  }

  List<dynamic> _list(Object? value) {
    if (value is List) {
      return value;
    }
    throw const ApiException('Sunucu beklenen JSON listesini döndürmedi.');
  }

  // -------------------------------------------------------------------------
  // Sistem sağlığı
  // -------------------------------------------------------------------------

  /// Ayrıntılı sağlık raporu (Ollama, bge-m3, ChromaDB, OCR bileşenleri).
  Future<HealthStatus> health() async =>
      HealthStatus.fromJson(_map(await _send('GET', '/health')));

  /// Hızlı çevrimiçi kontrolü: `GET /health/live` 200 dönerse true.
  Future<bool> isAlive({Duration timeout = const Duration(seconds: 4)}) async {
    try {
      final response = await _http.get(_uri('/health/live')).timeout(timeout);
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  // -------------------------------------------------------------------------
  // Hibrit LLM ayarları
  // -------------------------------------------------------------------------

  /// Etkin modu, bulut sağlayıcısını ve maskeli anahtarı döndürür.
  Future<LlmSettings> getLlmSettings() async =>
      LlmSettings.fromJson(_map(await _send('GET', '/api/settings/llm')));

  /// Kısmi güncelleme; `null` bırakılan alanlar değişmez.
  ///
  /// [cloudApiKey] boş gönderilirse sunucu mevcut anahtarı korur.
  Future<LlmSettings> updateLlmSettings({
    String? llmMode,
    String? cloudProvider,
    String? cloudApiKey,
    String? cloudModel,
    String? cloudBaseUrl,
  }) async {
    final body = <String, Object?>{
      'llm_mode': ?llmMode,
      'cloud_provider': ?cloudProvider,
      'cloud_api_key': ?cloudApiKey,
      'cloud_model': ?cloudModel,
      'cloud_base_url': ?cloudBaseUrl,
    };
    final raw = await _send('PUT', '/api/settings/llm', body: body);
    return LlmSettings.fromJson(_map(raw));
  }

  /// Kayıtlı ayarları siler; sunucu ortam değişkenlerine/varsayılana döner.
  Future<void> resetLlmSettings() async {
    await _send('DELETE', '/api/settings/llm');
  }

  /// Bulut sağlayıcısının model listesini çekerek anahtar/ucu doğrular.
  Future<LlmTestResult> testCloudLlm() async => LlmTestResult.fromJson(
    _map(
      await _send(
        'POST',
        '/api/settings/llm/test',
        timeout: const Duration(seconds: 20),
      ),
    ),
  );

  // -------------------------------------------------------------------------
  // Dersler
  // -------------------------------------------------------------------------

  Future<List<Course>> listCourses() async {
    final raw = _list(await _send('GET', '/api/courses'));
    return raw
        .whereType<Map<String, dynamic>>()
        .map(Course.fromJson)
        .toList(growable: false);
  }

  Future<Course> createCourse({
    required String name,
    String description = '',
  }) async {
    final raw = await _send(
      'POST',
      '/api/courses',
      body: {'name': name, 'description': description},
    );
    return Course.fromJson(_map(raw));
  }

  Future<Course> getCourse(String courseId) async =>
      Course.fromJson(_map(await _send('GET', '/api/courses/$courseId')));

  Future<Course> updateCourse(
    String courseId, {
    String? name,
    String? description,
  }) async {
    final body = <String, Object?>{};
    if (name != null) {
      body['name'] = name;
    }
    if (description != null) {
      body['description'] = description;
    }
    final raw = await _send('PATCH', '/api/courses/$courseId', body: body);
    return Course.fromJson(_map(raw));
  }

  Future<void> deleteCourse(String courseId) async {
    await _send('DELETE', '/api/courses/$courseId');
  }

  // -------------------------------------------------------------------------
  // PDF belgeleri
  // -------------------------------------------------------------------------

  Future<List<PdfDocument>> listDocuments(String courseId) async {
    final raw = _list(await _send('GET', '/api/courses/$courseId/documents'));
    return raw
        .whereType<Map<String, dynamic>>()
        .map(PdfDocument.fromJson)
        .toList(growable: false);
  }

  Future<PdfDocument> getDocument(String documentId) async =>
      PdfDocument.fromJson(
        _map(await _send('GET', '/api/documents/$documentId')),
      );

  /// PDF yükler (SHA-256 mükerrerinde sunucu 409 döner → [ApiException.isConflict]).
  Future<List<PdfDocument>> uploadDocuments(
    String courseId, {
    required List<String> filePaths,
    Duration timeout = const Duration(minutes: 3),
  }) async {
    final request = http.MultipartRequest(
      'POST',
      _uri('/api/courses/$courseId/documents'),
    )..headers['accept'] = 'application/json';
    for (final path in filePaths) {
      request.files.add(await http.MultipartFile.fromPath('files', path));
    }
    try {
      final streamed = await _http.send(request).timeout(timeout);
      final response = await http.Response.fromStream(
        streamed,
      ).timeout(timeout);
      if (response.statusCode >= 400) {
        throw ApiException.fromHttp(
          response.statusCode,
          utf8.decode(response.bodyBytes, allowMalformed: true),
        );
      }
      final raw = _list(jsonDecode(utf8.decode(response.bodyBytes)));
      return raw
          .whereType<Map<String, dynamic>>()
          .map(PdfDocument.fromJson)
          .toList(growable: false);
    } on ApiException {
      rethrow;
    } on TimeoutException {
      throw ApiException.network('PDF yükleme zaman aşımına uğradı.');
    } on http.ClientException catch (error) {
      throw ApiException.network(
        'Yükleme sırasında bağlantı koptu: ${error.message}',
      );
    }
  }

  Future<DocumentDeleteResult> deleteDocument(String documentId) async {
    final raw = _map(await _send('DELETE', '/api/documents/$documentId'));
    return DocumentDeleteResult(
      documentId: raw['document_id']?.toString() ?? documentId,
      removedChunks: (raw['removed_chunks'] as num?)?.toInt() ?? 0,
    );
  }

  /// İndeksleme ilerlemesi (SSE). Akış belge hazır/hata olunca tamamlanır.
  Stream<SseEvent> documentStatusStream(String documentId) =>
      _sse.connect(uri: _uri('/api/documents/$documentId/status'));

  /// Sayfa kanıtı önizleme adresi (`GET /api/documents/{id}/pages/{n}/preview`).
  ///
  /// [quote] verilirse sunucu alıntının ilk anlamlı 4–8 kelimesini sayfada sarı
  /// vurguyla işaretler; [dpi] görüntü çözünürlüğüdür (sunucu 72–200 arası
  /// kabul eder, varsayılan 130).
  Uri documentPagePreviewUrl(
    String documentId,
    int pageNumber, {
    String? quote,
    int dpi = 130,
  }) => _uri('/api/documents/$documentId/pages/$pageNumber/preview', {
    'q': quote,
    'dpi': dpi,
  });

  /// Sayfanın PNG baytlarını indirir (sohbet atfından açılan görsel kanıt).
  ///
  /// Görüntü JSON değildir: baytlar doğrudan döndürülür, hata durumunda
  /// sunucunun hata zarfı [ApiException]'a çevrilir.
  Future<Uint8List> fetchPagePreview(
    String documentId,
    int pageNumber, {
    String? quote,
    int dpi = 130,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final uri = documentPagePreviewUrl(
      documentId,
      pageNumber,
      quote: quote,
      dpi: dpi,
    );
    try {
      final response = await _http
          .get(uri, headers: const {'accept': 'image/png'})
          .timeout(timeout);
      if (response.statusCode >= 400) {
        throw ApiException.fromHttp(
          response.statusCode,
          utf8.decode(response.bodyBytes, allowMalformed: true),
        );
      }
      if (response.bodyBytes.isEmpty) {
        throw const ApiException('Sunucu boş bir önizleme döndürdü.');
      }
      return response.bodyBytes;
    } on ApiException {
      rethrow;
    } on TimeoutException {
      throw ApiException.network('Sayfa önizlemesi zaman aşımına uğradı.');
    } on http.ClientException catch (error) {
      throw ApiException.network(
        'Sayfa önizlemesi alınamadı: ${error.message}',
      );
    }
  }

  // -------------------------------------------------------------------------
  // Ders notları
  // -------------------------------------------------------------------------

  Future<Note> createNote(
    NoteStreamRequest request, {
    Duration timeout = const Duration(minutes: 5),
  }) async {
    final raw = await _send(
      'POST',
      '/api/notes',
      body: request.toJson(),
      timeout: timeout,
    );
    return Note.fromJson(_map(raw));
  }

  /// Map-Reduce üretimini SSE ile açar: `stage` → `token`* → `done` | `error`.
  Stream<SseEvent> noteStream(NoteStreamRequest request) => _sse.connect(
    uri: _uri('/api/notes/stream'),
    method: 'POST',
    body: request.toJson(),
  );

  Future<List<Note>> listNotes({String? courseId, int limit = 50}) async {
    final raw = _list(
      await _send(
        'GET',
        '/api/notes',
        query: {'course_id': courseId, 'limit': limit},
      ),
    );
    return raw
        .whereType<Map<String, dynamic>>()
        .map(Note.fromJson)
        .toList(growable: false);
  }

  Future<Note> getNote(String noteId) async =>
      Note.fromJson(_map(await _send('GET', '/api/notes/$noteId')));

  Future<void> deleteNote(String noteId) async {
    await _send('DELETE', '/api/notes/$noteId');
  }

  /// Notu `.md` veya `.pdf` olarak indirir (bayt + dosya adı).
  Future<ExportFile> exportNote(
    String noteId, {
    String format = 'md',
    Duration timeout = const Duration(minutes: 2),
  }) async {
    final uri = _uri('/api/notes/$noteId/export', {'format': format});
    try {
      final response = await _http.get(uri).timeout(timeout);
      if (response.statusCode >= 400) {
        throw ApiException.fromHttp(
          response.statusCode,
          utf8.decode(response.bodyBytes, allowMalformed: true),
        );
      }
      final filename =
          filenameFromDisposition(response.headers['content-disposition']) ??
          'not-$noteId.$format';
      return ExportFile(
        filename: filename,
        bytes: response.bodyBytes,
        mimeType:
            response.headers['content-type'] ?? 'application/octet-stream',
      );
    } on ApiException {
      rethrow;
    } on TimeoutException {
      throw ApiException.network('Dışa aktarma zaman aşımına uğradı.');
    } on http.ClientException catch (error) {
      throw ApiException.network('Dışa aktarma başarısız: ${error.message}');
    }
  }

  // -------------------------------------------------------------------------
  // RAG sohbet
  // -------------------------------------------------------------------------

  Future<AskResult> ask({
    required String courseId,
    required String question,
    String? sessionId,
    List<String>? documentIds,
    int? topK,
    Duration timeout = const Duration(minutes: 3),
  }) async {
    final raw = await _send(
      'POST',
      '/api/chat/ask',
      body: {
        'course_id': courseId,
        'question': question,
        'session_id': sessionId,
        'document_ids': documentIds,
        'top_k': topK,
      },
      timeout: timeout,
    );
    return AskResult.fromJson(_map(raw));
  }

  /// `meta` → `citations` → `token`* → `done`; hata olursa `error`.
  Stream<SseEvent> chatStream({
    required String courseId,
    required String question,
    String? sessionId,
    List<String>? documentIds,
    int? topK,
  }) => _sse.connect(
    uri: _uri('/api/chat/ask/stream'),
    method: 'POST',
    body: {
      'course_id': courseId,
      'question': question,
      'session_id': sessionId,
      'document_ids': documentIds,
      'top_k': topK,
    },
  );

  Future<List<ChatTurn>> chatHistory(
    String courseId, {
    String? sessionId,
    int limit = 100,
  }) async {
    final raw = _list(
      await _send(
        'GET',
        '/api/courses/$courseId/chat/history',
        query: {'session_id': sessionId, 'limit': limit},
      ),
    );
    return raw
        .whereType<Map<String, dynamic>>()
        .map(ChatTurn.fromJson)
        .toList(growable: false);
  }

  Future<void> clearChatHistory(String courseId, {String? sessionId}) async {
    await _send(
      'DELETE',
      '/api/courses/$courseId/chat/history',
      query: {'session_id': sessionId},
    );
  }

  // -------------------------------------------------------------------------
  // Çalışma seti (flashcard + quiz)
  // -------------------------------------------------------------------------

  Future<StudySet> generateStudySet({
    required String courseId,
    String? noteId,
    int cardCount = 10,
    int questionCount = 5,
    Duration timeout = const Duration(minutes: 5),
  }) async {
    final raw = await _send(
      'POST',
      '/api/study/generate',
      body: {
        'course_id': courseId,
        'note_id': noteId,
        'card_count': cardCount,
        'question_count': questionCount,
      },
      timeout: timeout,
    );
    return StudySet.fromJson(_map(raw));
  }

  Future<List<Flashcard>> dueFlashcards({
    String? courseId,
    int limit = 50,
  }) async {
    final raw = _list(
      await _send(
        'GET',
        '/api/study/due',
        query: {'course_id': courseId, 'limit': limit},
      ),
    );
    return raw
        .whereType<Map<String, dynamic>>()
        .map(Flashcard.fromJson)
        .toList(growable: false);
  }

  Future<List<Flashcard>> courseFlashcards(String courseId) async {
    final raw = _list(await _send('GET', '/api/courses/$courseId/flashcards'));
    return raw
        .whereType<Map<String, dynamic>>()
        .map(Flashcard.fromJson)
        .toList(growable: false);
  }

  Future<List<QuizQuestion>> courseQuiz(
    String courseId, {
    int limit = 20,
    int offset = 0,
  }) async {
    final raw = _list(
      await _send(
        'GET',
        '/api/courses/$courseId/quiz',
        query: {'limit': limit, 'offset': offset},
      ),
    );
    return raw
        .whereType<Map<String, dynamic>>()
        .map(QuizQuestion.fromJson)
        .toList(growable: false);
  }

  Future<ReviewResult> reviewFlashcard(
    String cardId, {
    required int quality,
  }) async {
    final raw = await _send(
      'POST',
      '/api/flashcards/$cardId/review',
      body: {'quality': quality},
    );
    return ReviewResult.fromJson(_map(raw));
  }

  // -------------------------------------------------------------------------
  // Feynman aktif öğrenme
  // -------------------------------------------------------------------------

  /// Anlatımı ders materyaline göre değerlendirir; sunucu sonucu kaydeder.
  ///
  /// Dersin indekslenmiş içeriği yoksa sunucu `404` döner; model geçerli JSON
  /// üretemezse `503`. Her ikisi de [ApiException] olarak yükselir.
  Future<FeynmanEvaluation> evaluateFeynman({
    required String courseId,
    required String topic,
    required String explanation,
    int? topK,
    Duration timeout = const Duration(minutes: 3),
  }) async {
    final raw = await _send(
      'POST',
      '/api/courses/$courseId/feynman/evaluate',
      body: {'topic': topic, 'explanation': explanation, 'top_k': topK},
      timeout: timeout,
    );
    return FeynmanEvaluation.fromJson(_map(raw));
  }

  /// Geçmiş değerlendirmeler (yeniden eskiye).
  Future<List<FeynmanEvaluation>> feynmanHistory(
    String courseId, {
    int limit = 20,
  }) async {
    final raw = _list(
      await _send(
        'GET',
        '/api/courses/$courseId/feynman/history',
        query: {'limit': limit},
      ),
    );
    return raw
        .whereType<Map<String, dynamic>>()
        .map(FeynmanEvaluation.fromJson)
        .toList(growable: false);
  }

  Future<void> deleteFeynmanSession(String sessionId) async {
    await _send('DELETE', '/api/feynman/$sessionId');
  }

  // -------------------------------------------------------------------------
  // Çıkmış soru eşleştirici (%100 offline, LLM çağrısı yok)
  // -------------------------------------------------------------------------

  /// Geçmiş sınav PDF'ini **veya** yapıştırılan soruları ders materyaline eşleştirir.
  ///
  /// Sunucu üretici modeli çağırmaz: sorular hibrit getirimle (bge-m3 + BM25)
  /// sayfalara eşleştirilir, bu yüzden yanıt saniyeler içinde döner. [pdfPath]
  /// `null` ise [questionsText] zorunludur.
  Future<ExamAnalysis> analyzeExam(
    String courseId, {
    String? pdfPath,
    String questionsText = '',
    List<String> documentIds = const [],
    int maxQuestions = 40,
    Duration timeout = const Duration(minutes: 2),
  }) async {
    final request = http.MultipartRequest(
      'POST',
      _uri('/api/courses/$courseId/exam-analyze'),
    )..headers['accept'] = 'application/json';
    request.fields['questions_text'] = questionsText;
    request.fields['max_questions'] = '$maxQuestions';
    if (documentIds.isNotEmpty) {
      request.fields['document_ids'] = documentIds.join(',');
    }
    if (pdfPath != null && pdfPath.isNotEmpty) {
      request.files.add(await http.MultipartFile.fromPath('file', pdfPath));
    }
    try {
      final streamed = await _http.send(request).timeout(timeout);
      final response = await http.Response.fromStream(
        streamed,
      ).timeout(timeout);
      if (response.statusCode >= 400) {
        throw ApiException.fromHttp(
          response.statusCode,
          utf8.decode(response.bodyBytes, allowMalformed: true),
        );
      }
      return ExamAnalysis.fromJson(
        _map(jsonDecode(utf8.decode(response.bodyBytes))),
      );
    } on ApiException {
      rethrow;
    } on TimeoutException {
      throw ApiException.network('Sınav analizi zaman aşımına uğradı.');
    } on http.ClientException catch (error) {
      throw ApiException.network('Sınav analizi başarısız: ${error.message}');
    } on FormatException {
      throw const ApiException('Sunucu geçersiz bir yanıt döndürdü.');
    }
  }

  static String? filenameFromDisposition(String? header) {
    if (header == null || header.isEmpty) {
      return null;
    }
    final utf8Match = RegExp(
      r"filename\*=UTF-8''([^;]+)",
      caseSensitive: false,
    ).firstMatch(header);
    if (utf8Match != null) {
      try {
        return Uri.decodeComponent(utf8Match.group(1)!);
      } on ArgumentError {
        return utf8Match.group(1);
      }
    }
    final plain = RegExp(
      r'filename="?([^";]+)"?',
      caseSensitive: false,
    ).firstMatch(header);
    return plain?.group(1);
  }
}

/// Belge silme yanıtı.
class DocumentDeleteResult {
  const DocumentDeleteResult({
    required this.documentId,
    this.removedChunks = 0,
  });

  final String documentId;
  final int removedChunks;
}
