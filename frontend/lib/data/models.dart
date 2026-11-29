/// API + yerel veritabanı arasında paylaşılan, arayüzün gördüğü modeller.
library;

import 'dart:typed_data';

// ---------------------------------------------------------------------------
// Yardımcılar
// ---------------------------------------------------------------------------

String _str(Object? value, [String fallback = '']) =>
    value == null ? fallback : value.toString();

int _int(Object? value, [int fallback = 0]) =>
    value is num ? value.toInt() : int.tryParse(_str(value)) ?? fallback;

double _double(Object? value, [double fallback = 0]) =>
    value is num ? value.toDouble() : double.tryParse(_str(value)) ?? fallback;

DateTime? _dateOrNull(Object? value) {
  if (value == null) {
    return null;
  }
  if (value is DateTime) {
    return value;
  }
  return DateTime.tryParse(value.toString())?.toLocal();
}

DateTime _date(Object? value, [DateTime? fallback]) =>
    _dateOrNull(value) ?? fallback ?? DateTime.fromMillisecondsSinceEpoch(0);

Map<String, dynamic> _map(Object? value) =>
    value is Map<String, dynamic> ? value : const {};

List<dynamic> _list(Object? value) => value is List ? value : const [];

// ---------------------------------------------------------------------------
// Sistem sağlığı
// ---------------------------------------------------------------------------

class HealthComponent {
  const HealthComponent({
    required this.name,
    required this.state,
    this.detail = '',
  });

  factory HealthComponent.fromJson(Map<String, dynamic> json) =>
      HealthComponent(
        name: _str(json['name']),
        state: _str(json['state'], 'unknown'),
        detail: _str(json['detail']),
      );

  final String name;
  final String state;
  final String detail;

  bool get isOk => state == 'ok';
  bool get isDisabled => state == 'disabled';
}

class HealthStatus {
  const HealthStatus({
    required this.status,
    required this.app,
    required this.version,
    required this.models,
    required this.components,
  });

  factory HealthStatus.fromJson(Map<String, dynamic> json) => HealthStatus(
    status: _str(json['status'], 'unknown'),
    app: _str(json['app'], 'Ders Asistanı'),
    version: _str(json['version'], '-'),
    models: _map(json['models']),
    components: _list(json['components'])
        .whereType<Map<String, dynamic>>()
        .map(HealthComponent.fromJson)
        .toList(growable: false),
  );

  final String status;
  final String app;
  final String version;
  final Map<String, dynamic> models;
  final List<HealthComponent> components;

  bool get isOk => status == 'ok';

  String get llmModel => _str(models['llm'], 'qwen2.5:3b');
  String get embeddingModel => _str(models['embedding'], 'bge-m3');

  HealthComponent? component(String name) {
    for (final item in components) {
      if (item.name == name) {
        return item;
      }
    }
    return null;
  }
}

// ---------------------------------------------------------------------------
// Ders
// ---------------------------------------------------------------------------

class Course {
  const Course({
    required this.id,
    required this.name,
    required this.description,
    required this.createdAt,
    required this.updatedAt,
    this.documentCount = 0,
    this.noteCount = 0,
    this.chunkCount = 0,
    this.dueCount = 0,
  });

  factory Course.fromJson(Map<String, dynamic> json) => Course(
    id: _str(json['id']),
    name: _str(json['name']),
    description: _str(json['description']),
    createdAt: _date(json['created_at']),
    updatedAt: _date(json['updated_at']),
    documentCount: _int(json['document_count']),
    noteCount: _int(json['note_count']),
    chunkCount: _int(json['chunk_count']),
  );

  final String id;
  final String name;
  final String description;
  final DateTime createdAt;
  final DateTime updatedAt;
  final int documentCount;
  final int noteCount;
  final int chunkCount;

  /// Yerel önbellekte tekrar zamanı gelmiş kart sayısı.
  final int dueCount;

  Course copyWith({int? dueCount, int? documentCount, int? noteCount}) =>
      Course(
        id: id,
        name: name,
        description: description,
        createdAt: createdAt,
        updatedAt: updatedAt,
        documentCount: documentCount ?? this.documentCount,
        noteCount: noteCount ?? this.noteCount,
        chunkCount: chunkCount,
        dueCount: dueCount ?? this.dueCount,
      );
}

// ---------------------------------------------------------------------------
// PDF belgesi
// ---------------------------------------------------------------------------

class DocumentStatuses {
  const DocumentStatuses._();

  static const pending = 'pending';
  static const indexing = 'indexing';
  static const ready = 'ready';
  static const failed = 'failed';

  static String label(String status) => switch (status) {
    pending => 'Kuyrukta',
    indexing => 'İşleniyor',
    ready => 'Hazır',
    failed => 'Başarısız',
    _ => status,
  };

  static bool isTerminal(String status) => status == ready || status == failed;
}

class PdfDocument {
  const PdfDocument({
    required this.id,
    required this.courseId,
    required this.fileName,
    required this.status,
    required this.createdAt,
    this.pageCount = 0,
    this.chunkCount = 0,
    this.ocrPages = 0,
    this.errorMessage,
  });

  factory PdfDocument.fromJson(Map<String, dynamic> json) => PdfDocument(
    id: _str(json['id']),
    courseId: _str(json['course_id']),
    fileName: _str(json['file_name']),
    status: _str(json['status'], DocumentStatuses.pending),
    pageCount: _int(json['page_count']),
    chunkCount: _int(json['chunk_count']),
    ocrPages: _int(json['ocr_page_count']),
    errorMessage: json['error_message']?.toString(),
    createdAt: _date(json['created_at']),
  );

  final String id;
  final String courseId;
  final String fileName;
  final String status;
  final int pageCount;
  final int chunkCount;
  final int ocrPages;
  final String? errorMessage;
  final DateTime createdAt;

  bool get isReady => status == DocumentStatuses.ready;
  bool get isFailed => status == DocumentStatuses.failed;
  bool get isProcessing =>
      status == DocumentStatuses.pending || status == DocumentStatuses.indexing;
}

class DocumentProgress {
  const DocumentProgress({
    required this.documentId,
    required this.status,
    required this.stage,
    this.message = '',
    this.progress = 0,
  });

  factory DocumentProgress.fromJson(Map<String, dynamic> json) =>
      DocumentProgress(
        documentId: _str(json['document_id']),
        status: _str(json['status'], DocumentStatuses.indexing),
        stage: _str(json['stage']),
        message: _str(json['message']),
        progress: _double(json['progress']).clamp(0.0, 1.0),
      );

  final String documentId;
  final String status;
  final String stage;
  final String message;
  final double progress;

  bool get isTerminal => DocumentStatuses.isTerminal(status);

  String get stageLabel => switch (stage) {
    'stored' => 'Dosya kaydedildi',
    'extracted' => 'Sayfalar çıkarılıyor',
    'chunked' => 'Metin parçalanıyor',
    'embedding' => 'Vektörler hesaplanıyor',
    'done' || 'ready' => 'İndeksleme tamamlandı',
    'error' || 'failed' => 'İndeksleme başarısız',
    _ => 'İndeksleniyor',
  };
}

// ---------------------------------------------------------------------------
// Ders notu
// ---------------------------------------------------------------------------

class NoteFormats {
  const NoteFormats._();

  static const cornell = 'cornell';
  static const quickSummary = 'quick_summary';
  static const detailed = 'detailed';

  static const values = [cornell, quickSummary, detailed];

  static String label(String format) => switch (format) {
    cornell => 'Cornell Notu',
    quickSummary => 'Sınav Özeti / Cheat Sheet',
    detailed => 'Detaylı Konu Anlatımı',
    _ => format,
  };

  static String description(String format) => switch (format) {
    cornell => 'İpucu | Not | Özet sütunlarıyla tekrar dostu düzen',
    quickSummary => 'Sınav öncesi hızlı bakış: maddeler, formüller, tuzaklar',
    detailed => 'Başlıklı, örnekli ve açıklamalı uzun konu anlatımı',
    _ => '',
  };
}

class NoteFocuses {
  const NoteFocuses._();

  static const concepts = 'concepts';
  static const formulas = 'formulas';
  static const exam = 'exam';

  static const values = [concepts, formulas, exam];

  static String label(String focus) => switch (focus) {
    concepts => 'Temel Kavramlar',
    formulas => 'Formül & Tanım',
    exam => 'Sınav Odaklı',
    _ => focus,
  };
}

class Note {
  const Note({
    required this.id,
    required this.courseId,
    required this.title,
    required this.format,
    required this.focus,
    required this.createdAt,
    this.markdown = '',
    this.excerpt = '',
    this.charCount = 0,
    this.model = '',
  });

  factory Note.fromJson(Map<String, dynamic> json) => Note(
    id: _str(json['id']),
    courseId: _str(json['course_id']),
    title: _str(json['title']),
    format: _str(json['format'], NoteFormats.detailed),
    focus: _str(json['focus'], NoteFocuses.concepts),
    markdown: _str(json['markdown']),
    excerpt: _str(json['excerpt']),
    charCount: _int(json['char_count']),
    model: _str(json['model']),
    createdAt: _date(json['created_at']),
  );

  final String id;
  final String courseId;
  final String title;
  final String format;
  final String focus;
  final String markdown;
  final String excerpt;
  final int charCount;
  final String model;
  final DateTime createdAt;

  String get preview => excerpt.isNotEmpty
      ? excerpt
      : markdown.replaceAll(RegExp(r'\s+'), ' ').trim();
}

class NoteStreamRequest {
  const NoteStreamRequest({
    required this.courseId,
    required this.format,
    required this.focus,
    this.title,
    this.documentIds,
    this.save = true,
  });

  final String courseId;
  final String format;
  final String focus;
  final String? title;
  final List<String>? documentIds;
  final bool save;

  Map<String, dynamic> toJson() => {
    'course_id': courseId,
    'format': format,
    'focus': focus,
    if (title != null && title!.trim().isNotEmpty) 'title': title!.trim(),
    if (documentIds != null && documentIds!.isNotEmpty)
      'document_ids': documentIds,
    'save': save,
  };
}

// ---------------------------------------------------------------------------
// Sohbet
// ---------------------------------------------------------------------------

class Citation {
  const Citation({
    required this.docId,
    required this.fileName,
    this.pageNumber = 0,
    this.chunkId = '',
    this.snippet = '',
    this.score = 0,
  });

  factory Citation.fromJson(Map<String, dynamic> json) => Citation(
    docId: _str(json['doc_id']),
    fileName: _str(json['file_name'], 'Belge'),
    pageNumber: _int(json['page_number']),
    chunkId: _str(json['chunk_id']),
    snippet: _str(json['snippet']),
    score: _double(json['score']),
  );

  final String docId;
  final String fileName;
  final int pageNumber;
  final String chunkId;
  final String snippet;
  final double score;

  /// `[DosyaAdı.pdf, s. 12]`
  String get label => pageNumber > 0
      ? '[$fileName, s. $pageNumber]'
      : '[$fileName]';

  static List<Citation> listFrom(Object? raw) => _list(raw)
      .whereType<Map<String, dynamic>>()
      .map(Citation.fromJson)
      .toList(growable: false);
}

class ChatTurn {
  const ChatTurn({
    required this.id,
    required this.courseId,
    required this.sessionId,
    required this.role,
    required this.content,
    required this.createdAt,
    this.citations = const [],
    this.model = '',
    this.latencyMs = 0,
    this.streaming = false,
  });

  factory ChatTurn.fromJson(Map<String, dynamic> json) => ChatTurn(
    id: _str(json['id']),
    courseId: _str(json['course_id']),
    sessionId: _str(json['session_id']),
    role: _str(json['role'], 'user'),
    content: _str(json['content']),
    citations: Citation.listFrom(json['citations']),
    model: _str(json['model']),
    latencyMs: _int(json['latency_ms']),
    createdAt: _date(json['created_at']),
  );

  final String id;
  final String courseId;
  final String sessionId;
  final String role;
  final String content;
  final List<Citation> citations;
  final String model;
  final int latencyMs;
  final DateTime createdAt;

  /// Yerel veritabanındaki geçici satır (henüz sunucu kimliği yok).
  final bool streaming;

  bool get isUser => role == 'user';
  bool get isAssistant => role == 'assistant';

  ChatTurn withContent(String value) => ChatTurn(
    id: id,
    courseId: courseId,
    sessionId: sessionId,
    role: role,
    content: value,
    citations: citations,
    model: model,
    latencyMs: latencyMs,
    createdAt: createdAt,
    streaming: streaming,
  );

  ChatTurn withCitations(List<Citation> value) => ChatTurn(
    id: id,
    courseId: courseId,
    sessionId: sessionId,
    role: role,
    content: content,
    citations: value,
    model: model,
    latencyMs: latencyMs,
    createdAt: createdAt,
    streaming: streaming,
  );
}

class AskResult {
  const AskResult({
    required this.sessionId,
    required this.answer,
    required this.citations,
    this.model = '',
    this.latencyMs = 0,
    this.grounded = true,
  });

  factory AskResult.fromJson(Map<String, dynamic> json) => AskResult(
    sessionId: _str(json['session_id']),
    answer: _str(json['answer']),
    citations: Citation.listFrom(json['citations']),
    model: _str(json['model']),
    latencyMs: _int(json['latency_ms']),
    grounded: json['grounded'] != false,
  );

  final String sessionId;
  final String answer;
  final List<Citation> citations;
  final String model;
  final int latencyMs;
  final bool grounded;
}

// ---------------------------------------------------------------------------
// Flashcard + quiz
// ---------------------------------------------------------------------------

class Flashcard {
  const Flashcard({
    required this.id,
    required this.courseId,
    required this.front,
    required this.back,
    required this.dueAt,
    this.sourceRef = '',
    this.easeFactor = 2.5,
    this.intervalDays = 0,
    this.repetitions = 0,
    this.lastReviewedAt,
  });

  factory Flashcard.fromJson(Map<String, dynamic> json) => Flashcard(
    id: _str(json['id']),
    courseId: _str(json['course_id']),
    front: _str(json['front']),
    back: _str(json['back']),
    sourceRef: _str(json['source_ref']),
    easeFactor: _double(json['ease_factor'], 2.5),
    intervalDays: _int(json['interval_days']),
    repetitions: _int(json['repetitions']),
    dueAt: _date(json['due_at'], DateTime.now()),
    lastReviewedAt: _dateOrNull(json['last_reviewed_at']),
  );

  final String id;
  final String courseId;
  final String front;
  final String back;
  final String sourceRef;
  final double easeFactor;
  final int intervalDays;
  final int repetitions;
  final DateTime dueAt;
  final DateTime? lastReviewedAt;

  bool isDue([DateTime? now]) =>
      !dueAt.isAfter((now ?? DateTime.now()).toUtc());

  String get scheduleLabel => intervalDays <= 1
      ? 'Yeni / 1 gün'
      : '$intervalDays gün aralık · ${easeFactor.toStringAsFixed(2)} kolaylık';
}

class ReviewResult {
  const ReviewResult({
    required this.id,
    required this.easeFactor,
    required this.intervalDays,
    required this.repetitions,
    required this.dueAt,
  });

  factory ReviewResult.fromJson(Map<String, dynamic> json) => ReviewResult(
    id: _str(json['id']),
    easeFactor: _double(json['ease_factor'], 2.5),
    intervalDays: _int(json['interval_days']),
    repetitions: _int(json['repetitions']),
    dueAt: _date(json['due_at'], DateTime.now()),
  );

  final String id;
  final double easeFactor;
  final int intervalDays;
  final int repetitions;
  final DateTime dueAt;
}

class QuizQuestion {
  const QuizQuestion({
    required this.id,
    required this.courseId,
    required this.question,
    required this.options,
    required this.correctIndex,
    this.explanation = '',
    this.sourceRef = '',
  });

  factory QuizQuestion.fromJson(Map<String, dynamic> json) => QuizQuestion(
    id: _str(json['id']),
    courseId: _str(json['course_id']),
    question: _str(json['question']),
    options: _list(json['options']).map((item) => _str(item)).toList(),
    correctIndex: _int(json['correct_index']),
    explanation: _str(json['explanation']),
    sourceRef: _str(json['source_ref']),
  );

  final String id;
  final String courseId;
  final String question;
  final List<String> options;
  final int correctIndex;
  final String explanation;
  final String sourceRef;
}

class StudySet {
  const StudySet({
    required this.courseId,
    required this.flashcards,
    required this.quiz,
    this.noteId,
    this.model = '',
  });

  factory StudySet.fromJson(Map<String, dynamic> json) => StudySet(
    courseId: _str(json['course_id']),
    noteId: json['note_id']?.toString(),
    model: _str(json['model']),
    flashcards: _list(json['flashcards'])
        .whereType<Map<String, dynamic>>()
        .map(Flashcard.fromJson)
        .toList(growable: false),
    quiz: _list(json['quiz'])
        .whereType<Map<String, dynamic>>()
        .map(QuizQuestion.fromJson)
        .toList(growable: false),
  );

  final String courseId;
  final String? noteId;
  final String model;
  final List<Flashcard> flashcards;
  final List<QuizQuestion> quiz;
}

// ---------------------------------------------------------------------------
// SSE olayları
// ---------------------------------------------------------------------------

sealed class NoteStreamEvent {
  const NoteStreamEvent();
}

class NoteStageEvent extends NoteStreamEvent {
  const NoteStageEvent({
    required this.stage,
    this.message = '',
    this.progress = 0,
    this.index,
    this.total,
  });

  factory NoteStageEvent.fromJson(Map<String, dynamic> json) => NoteStageEvent(
    stage: _str(json['stage']),
    message: _str(json['message']),
    progress: _double(json['progress']).clamp(0.0, 1.0),
    index: json['index'] == null ? null : _int(json['index']),
    total: json['total'] == null ? null : _int(json['total']),
  );

  final String stage;
  final String message;
  final double progress;
  final int? index;
  final int? total;

  String get label => switch (stage) {
    'mapping' => 'Kaynaklar taranıyor',
    'reducing' => 'Not birleştiriliyor',
    'done' => 'Tamamlandı',
    _ => stage.isEmpty ? 'Hazırlanıyor' : stage,
  };
}

class NoteTokenEvent extends NoteStreamEvent {
  const NoteTokenEvent(this.text);

  final String text;
}

class NoteDoneEvent extends NoteStreamEvent {
  const NoteDoneEvent({
    required this.title,
    required this.charCount,
    required this.model,
    this.note,
    this.warnings = const [],
  });

  factory NoteDoneEvent.fromJson(Map<String, dynamic> json) {
    final rawNote = json['note'];
    return NoteDoneEvent(
      title: _str(json['title']),
      charCount: _int(json['char_count']),
      model: _str(json['model']),
      note: rawNote is Map<String, dynamic> ? Note.fromJson(rawNote) : null,
      warnings: _list(json['warnings']).map((item) => _str(item)).toList(),
    );
  }

  final String title;
  final int charCount;
  final String model;
  final Note? note;
  final List<String> warnings;
}

class NoteErrorEvent extends NoteStreamEvent {
  const NoteErrorEvent(this.message);

  final String message;
}

sealed class ChatStreamEvent {
  const ChatStreamEvent();
}

class ChatMetaEvent extends ChatStreamEvent {
  const ChatMetaEvent({
    required this.model,
    this.sessionId,
    this.retrievedChunks = 0,
  });

  factory ChatMetaEvent.fromJson(Map<String, dynamic> json) => ChatMetaEvent(
    model: _str(json['model']),
    sessionId: json['session_id']?.toString(),
    retrievedChunks: _int(json['retrieved_chunks']),
  );

  final String model;
  final String? sessionId;
  final int retrievedChunks;
}

class ChatCitationsEvent extends ChatStreamEvent {
  const ChatCitationsEvent(this.citations);

  factory ChatCitationsEvent.fromJson(Map<String, dynamic> json) =>
      ChatCitationsEvent(Citation.listFrom(json['citations']));

  final List<Citation> citations;
}

class ChatTokenEvent extends ChatStreamEvent {
  const ChatTokenEvent(this.text);

  final String text;
}

class ChatDoneEvent extends ChatStreamEvent {
  const ChatDoneEvent({
    required this.sessionId,
    this.latencyMs = 0,
    this.grounded = true,
    this.citations = const [],
    this.model = '',
  });

  factory ChatDoneEvent.fromJson(Map<String, dynamic> json) => ChatDoneEvent(
    sessionId: _str(json['session_id']),
    latencyMs: _int(json['latency_ms']),
    grounded: json['grounded'] != false,
    citations: Citation.listFrom(json['citations']),
    model: _str(json['model']),
  );

  final String sessionId;
  final int latencyMs;
  final bool grounded;
  final List<Citation> citations;
  final String model;
}

class ChatErrorEvent extends ChatStreamEvent {
  const ChatErrorEvent(this.message);

  final String message;
}

// ---------------------------------------------------------------------------
// Dışa aktarma
// ---------------------------------------------------------------------------

class ExportFile {
  const ExportFile({
    required this.filename,
    required this.bytes,
    required this.mimeType,
  });

  final String filename;
  final Uint8List bytes;
  final String mimeType;

  bool get isPdf => mimeType.contains('pdf') || filename.endsWith('.pdf');
}
