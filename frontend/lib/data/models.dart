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
    this.extra = const {},
  });

  factory HealthComponent.fromJson(Map<String, dynamic> json) =>
      HealthComponent(
        name: _str(json['name']),
        state: _str(json['state'], 'unknown'),
        detail: _str(json['detail']),
        extra: _map(json['extra']),
      );

  final String name;
  final String state;
  final String detail;
  final Map<String, dynamic> extra;

  bool get isOk => state == 'ok';
  bool get isDisabled => state == 'disabled';

  String extraText(String key) => _str(extra[key]);

  bool extraBool(String key) => extra[key] == true;
}

/// Edge–Cloud yönlendirme sayaçları (`GET /health` → `telemetry`).
///
/// Sunucu her LLM çağrısını sayar: `localRatioPct` yükseldikçe işlerin daha
/// çoğu cihazda kalmış (daha gizli + daha ucuz) demektir.
class RouteTelemetry {
  const RouteTelemetry({
    this.localCalls = 0,
    this.cloudCalls = 0,
    this.fallbackCalls = 0,
    this.totalCalls = 0,
    this.localRatioPct = 0,
    this.cloudRatioPct = 0,
    this.avgLocalMs = 0,
    this.avgCloudMs = 0,
    this.lastEngine = '',
    this.lastPolicy = '',
    this.mode = '',
  });

  factory RouteTelemetry.fromJson(Map<String, dynamic> json) => RouteTelemetry(
    localCalls: _int(json['local_calls']),
    cloudCalls: _int(json['cloud_calls']),
    fallbackCalls: _int(json['fallback_calls']),
    totalCalls: _int(json['total_calls']),
    localRatioPct: _double(json['local_ratio_pct']),
    cloudRatioPct: _double(json['cloud_ratio_pct']),
    avgLocalMs: _int(json['avg_local_ms']),
    avgCloudMs: _int(json['avg_cloud_ms']),
    lastEngine: _str(json['last_engine']),
    lastPolicy: _str(json['last_policy']),
    mode: _str(json['mode']),
  );

  final int localCalls;
  final int cloudCalls;
  final int fallbackCalls;
  final int totalCalls;
  final double localRatioPct;
  final double cloudRatioPct;
  final int avgLocalMs;
  final int avgCloudMs;
  final String lastEngine;
  final String lastPolicy;
  final String mode;

  bool get hasData => totalCalls > 0;

  /// Motivasyon satırı: "Yerel %80 (1240 ms) · Bulut %20 (2100 ms) · 1 yedek".
  String get summaryLabel {
    if (!hasData) {
      return 'Henüz LLM çağrısı yapılmadı.';
    }
    final local = localRatioPct.toStringAsFixed(0);
    final cloud = cloudRatioPct.toStringAsFixed(0);
    final parts = <String>[
      'Yerel %$local ($localCalls çağrı, ${avgLocalMs}ms)',
      'Bulut %$cloud ($cloudCalls çağrı, ${avgCloudMs}ms)',
      if (fallbackCalls > 0) '$fallbackCalls yedek geçiş',
    ];
    return parts.join(' · ');
  }

  /// Gizlilik özeti: işlerin ne kadarı cihazda kaldı?
  String get privacyLabel {
    if (!hasData) {
      return 'Yönlendirme verisi birikiyor.';
    }
    return 'Çağrıların %${localRatioPct.toStringAsFixed(0)} kadarı cihazda kaldı.';
  }
}

class HealthStatus {
  const HealthStatus({
    required this.status,
    required this.app,
    required this.version,
    required this.models,
    required this.components,
    this.settings = const {},
    this.telemetry = const RouteTelemetry(),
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
    settings: _map(json['settings']),
    telemetry: RouteTelemetry.fromJson(_map(json['telemetry'])),
  );

  final String status;
  final String app;
  final String version;
  final Map<String, dynamic> models;
  final List<HealthComponent> components;
  final Map<String, dynamic> settings;

  bool get isOk => status == 'ok';

  String get llmModel => _str(models['llm'], 'qwen2.5:3b');
  String get embeddingModel => _str(models['embedding'], 'bge-m3');

  /// `auto`, `smart`, `cloud` veya `offline` (sunucunun etkin LLM modu).
  String get llmMode => _str(settings['llm_mode'], 'auto');

  String get llmModeLabel => switch (llmMode) {
    'smart' => 'Akıllı (Edge–Cloud)',
    'auto' => 'Hibrit',
    'cloud' => 'Bulut',
    'offline' => 'Yerel',
    _ => llmMode,
  };

  /// Edge–Cloud yönlendirme sayacı (`/health` → `telemetry`).
  final RouteTelemetry telemetry;

  /// Son çağrıda kullanılan motor: `cloud` / `offline`.
  String get engine {
    final llm = component('llm');
    final fromComponent = llm?.extraText('engine') ?? '';
    if (fromComponent.isNotEmpty) {
      return fromComponent;
    }
    if (llmMode == 'offline') {
      return 'offline';
    }
    return settings['cloud_enabled'] == true ? 'cloud' : 'offline';
  }

  /// Rozet için model: son çağrının modeli, yoksa yapılandırılmış LLM modeli.
  String get engineModel {
    final fromComponent = component('llm')?.extraText('model') ?? '';
    return fromComponent.isNotEmpty ? fromComponent : llmModel;
  }

  /// Bulut sağlayıcısı (`gemini`, `groq`, `openai`, `custom`).
  String get provider {
    final llm = component('llm');
    final fromComponent = llm?.extraText('provider') ?? '';
    if (fromComponent.isNotEmpty) {
      return fromComponent;
    }
    return _str(settings['cloud_provider']);
  }

  /// Son yanıt bulut yerine yerel modele düştüyse `true` (sunucu raporlar).
  bool get autoFallback =>
      component('llm')?.extraBool('fallback_used') ?? false;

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
// Hibrit LLM ayarları
// ---------------------------------------------------------------------------

/// `/api/settings/llm` yanıtı. API anahtarı asla tam olarak taşınmaz.
class LlmSettings {
  const LlmSettings({
    required this.llmMode,
    required this.cloudProvider,
    required this.cloudModel,
    this.cloudModelOverride = '',
    this.cloudBaseUrl = '',
    this.cloudConfigured = false,
    this.cloudKeySet = false,
    this.cloudApiKeyMasked = '',
    this.cloudTimeoutSeconds = 60,
    this.offlineModel = '',
    this.availableProviders = const [],
    this.defaultModels = const {},
    this.envLocked = const [],
    this.settingsFile = '',
  });

  factory LlmSettings.fromJson(Map<String, dynamic> json) => LlmSettings(
    llmMode: _str(json['llm_mode'], 'auto'),
    cloudProvider: _str(json['cloud_provider']),
    cloudModel: _str(json['cloud_model']),
    cloudModelOverride: _str(json['cloud_model_override']),
    cloudBaseUrl: _str(json['cloud_base_url']),
    cloudConfigured: json['cloud_configured'] == true,
    cloudKeySet: json['cloud_key_set'] == true,
    cloudApiKeyMasked: _str(json['cloud_api_key_masked']),
    cloudTimeoutSeconds: _double(json['cloud_timeout_seconds'], 60),
    offlineModel: _str(json['offline_model']),
    availableProviders: _list(
      json['available_providers'],
    ).map((item) => _str(item)).where((item) => item.isNotEmpty).toList(),
    defaultModels: _map(
      json['default_models'],
    ).map((key, value) => MapEntry(key, _str(value))),
    envLocked: _list(
      json['env_locked'],
    ).map((item) => _str(item)).where((item) => item.isNotEmpty).toList(),
    settingsFile: _str(json['settings_file']),
  );

  final String llmMode;
  final String cloudProvider;
  final String cloudModel;
  final String cloudModelOverride;
  final String cloudBaseUrl;
  final bool cloudConfigured;
  final bool cloudKeySet;
  final String cloudApiKeyMasked;
  final double cloudTimeoutSeconds;
  final String offlineModel;
  final List<String> availableProviders;
  final Map<String, String> defaultModels;
  final List<String> envLocked;
  final String settingsFile;

  bool get isHybrid => llmMode == 'auto';

  /// `smart` modu: kısa işler yerelde, uzun sentez bulutta.
  bool get isSmart => llmMode == 'smart';

  String get modeLabel => switch (llmMode) {
    'smart' => 'Akıllı (Edge–Cloud)',
    'auto' => 'Hibrit',
    'cloud' => 'Bulut',
    'offline' => 'Yerel',
    _ => llmMode,
  };

  String defaultModelFor(String provider) => defaultModels[provider] ?? '';

  bool isEnvLocked(String field) => envLocked.contains(field);
}

/// `/api/settings/llm/test` yanıtı (anahtar sızdırmaz).
class LlmTestResult {
  const LlmTestResult({
    required this.ok,
    this.provider = '',
    this.model = '',
    this.mode = 'auto',
    this.detail = '',
    this.models = const [],
  });

  factory LlmTestResult.fromJson(Map<String, dynamic> json) => LlmTestResult(
    ok: json['ok'] == true,
    provider: _str(json['provider']),
    model: _str(json['model']),
    mode: _str(json['mode'], 'auto'),
    detail: _str(json['detail']),
    models: _list(json['models']).map((item) => _str(item)).toList(),
  );

  final bool ok;
  final String provider;
  final String model;
  final String mode;
  final String detail;
  final List<String> models;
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
    this.pageStart,
    this.pageEnd,
  });

  final String courseId;
  final String format;
  final String focus;
  final String? title;
  final List<String>? documentIds;
  final bool save;

  /// Opsiyonel sayfa aralığı (1 tabanlı). İkisi de `null` ise tüm sayfalar.
  final int? pageStart;
  final int? pageEnd;

  /// Kullanıcıya gösterilecek aralık etiketi (aralık yoksa boş).
  String get pageRangeLabel {
    if (pageStart == null && pageEnd == null) {
      return '';
    }
    if (pageEnd == null) {
      return 's. $pageStart+';
    }
    if (pageStart == null) {
      return 's. 1-$pageEnd';
    }
    return 's. $pageStart-$pageEnd';
  }

  Map<String, dynamic> toJson() => {
    'course_id': courseId,
    'format': format,
    'focus': focus,
    if (title != null && title!.trim().isNotEmpty) 'title': title!.trim(),
    if (documentIds != null && documentIds!.isNotEmpty)
      'document_ids': documentIds,
    if (pageStart != null) 'page_start': pageStart,
    if (pageEnd != null) 'page_end': pageEnd,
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
  String get label =>
      pageNumber > 0 ? '[$fileName, s. $pageNumber]' : '[$fileName]';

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
// Feynman aktif öğrenme
// ---------------------------------------------------------------------------

/// Ustalık rozetleri: backend `MasteryLevel` ile aynı eşikler.
class MasteryLevels {
  const MasteryLevels._();

  static const beginner = 'beginner';
  static const developing = 'developing';
  static const proficient = 'proficient';
  static const mastered = 'mastered';

  /// Geçme eşiği: `iyi` ve üzeri (>= 65).
  static const passingScore = 65;

  /// Puanı rozete çevirir (sunucu `mastery` göndermezse yedek yol).
  static String fromScore(int score) {
    if (score >= 85) {
      return mastered;
    }
    if (score >= passingScore) {
      return proficient;
    }
    if (score >= 40) {
      return developing;
    }
    return beginner;
  }

  static String label(String mastery) => switch (mastery) {
    beginner => 'Başlangıç',
    developing => 'Gelişiyor',
    proficient => 'İyi',
    mastered => 'Ustalaştı',
    _ => mastery,
  };
}

/// Bağlamla çelişen tek bir yanlış anlama ve doğrusu.
class Misconception {
  const Misconception({
    required this.misconception,
    required this.correction,
    this.severity = 'medium',
  });

  factory Misconception.fromJson(Map<String, dynamic> json) => Misconception(
    misconception: _str(json['misconception']),
    correction: _str(json['correction']),
    severity: _str(json['severity'], 'medium'),
  );

  final String misconception;
  final String correction;

  /// `low` | `medium` | `high`.
  final String severity;

  String get severityLabel => switch (severity) {
    'low' => 'Düşük',
    'high' => 'Yüksek',
    _ => 'Orta',
  };

  Map<String, dynamic> toJson() => {
    'misconception': misconception,
    'correction': correction,
    'severity': severity,
  };

  static List<Misconception> listFrom(Object? raw) => _list(raw)
      .whereType<Map<String, dynamic>>()
      .map(Misconception.fromJson)
      .toList(growable: false);
}

/// Tek bir Feynman değerlendirmesi (kaydedilmişse `id` doludur).
class FeynmanEvaluation {
  const FeynmanEvaluation({
    required this.id,
    required this.courseId,
    required this.topic,
    required this.explanation,
    required this.score,
    required this.createdAt,
    this.mastery = MasteryLevels.beginner,
    this.masteryLabelOverride = '',
    this.feedback = '',
    this.missingPoints = const [],
    this.misconceptions = const [],
    this.followUpQuestion = '',
    this.citations = const [],
    this.retrievedChunks = 0,
    this.model = '',
    this.engine = '',
    this.provider = '',
    this.fallbackUsed = false,
    this.fallbackReason = '',
    this.latencyMs = 0,
  });

  factory FeynmanEvaluation.fromJson(Map<String, dynamic> json) {
    final score = _int(json['score']);
    return FeynmanEvaluation(
      id: _str(json['id']),
      courseId: _str(json['course_id']),
      topic: _str(json['topic']),
      explanation: _str(json['explanation']),
      score: score,
      mastery: _str(json['mastery'], MasteryLevels.fromScore(score)),
      masteryLabelOverride: _str(json['mastery_label']),
      feedback: _str(json['feedback']),
      missingPoints: _list(
        json['missing_points'],
      ).map((item) => _str(item)).where((item) => item.isNotEmpty).toList(),
      misconceptions: Misconception.listFrom(json['misconceptions']),
      followUpQuestion: _str(json['follow_up_question']),
      citations: Citation.listFrom(json['citations']),
      retrievedChunks: _int(json['retrieved_chunks']),
      model: _str(json['model']),
      engine: _str(json['engine']),
      provider: _str(json['provider']),
      fallbackUsed: json['fallback_used'] == true,
      fallbackReason: _str(json['fallback_reason']),
      latencyMs: _int(json['latency_ms']),
      createdAt: _date(json['created_at']),
    );
  }

  final String id;
  final String courseId;
  final String topic;
  final String explanation;
  final int score;

  /// `beginner` | `developing` | `proficient` | `mastered`.
  final String mastery;

  /// Sunucunun gönderdiği Türkçe rozet etiketi (boşsa yerelde hesaplanır).
  final String masteryLabelOverride;
  final String feedback;
  final List<String> missingPoints;
  final List<Misconception> misconceptions;
  final String followUpQuestion;
  final List<Citation> citations;
  final int retrievedChunks;
  final String model;
  final String engine;
  final String provider;
  final bool fallbackUsed;
  final String fallbackReason;
  final int latencyMs;
  final DateTime createdAt;

  String get masteryLabel => masteryLabelOverride.isNotEmpty
      ? masteryLabelOverride
      : MasteryLevels.label(mastery);

  int get misconceptionCount => misconceptions.length;

  /// Ustalık eşiği (>= 65) geçildi mi?
  bool get passed => score >= MasteryLevels.passingScore;

  /// Yüksek şiddetli yanılgı sayısı (arayüz rozetinde kullanılır).
  int get severeMisconceptionCount =>
      misconceptions.where((item) => item.severity == 'high').length;
}

// ---------------------------------------------------------------------------
// Çıkmış soru eşleştirici (exam-weighted study)
// ---------------------------------------------------------------------------

/// Eşleşen tek PDF sayfası (tıklanınca görsel kanıt açılır).
class ExamMatchPage {
  const ExamMatchPage({
    this.docId = '',
    this.fileName = 'belge.pdf',
    this.pageNumber = 0,
    this.chunkId = '',
    this.score = 0,
    this.snippet = '',
  });

  factory ExamMatchPage.fromJson(Map<String, dynamic> json) => ExamMatchPage(
    docId: _str(json['doc_id']),
    fileName: _str(json['file_name'], 'belge.pdf'),
    pageNumber: _int(json['page_number']),
    chunkId: _str(json['chunk_id']),
    score: _double(json['score']),
    snippet: _str(json['snippet']),
  );

  final String docId;
  final String fileName;
  final int pageNumber;
  final String chunkId;
  final double score;
  final String snippet;

  /// `Dosya.pdf, s. 42`
  String get label =>
      pageNumber > 0 ? '$fileName, s. $pageNumber' : fileName;

  bool get canPreview => docId.isNotEmpty && pageNumber > 0;
}

/// Tek sınav sorusunun materyaldeki en iyi eşleşmeleri.
class ExamQuestionMatch {
  const ExamQuestionMatch({
    required this.index,
    required this.question,
    this.matches = const [],
    this.topScore = 0,
    this.coverage = 'weak',
  });

  factory ExamQuestionMatch.fromJson(Map<String, dynamic> json) =>
      ExamQuestionMatch(
        index: _int(json['index']),
        question: _str(json['question']),
        matches: _list(json['matches'])
            .whereType<Map<String, dynamic>>()
            .map(ExamMatchPage.fromJson)
            .toList(growable: false),
        topScore: _double(json['top_score']),
        coverage: _str(json['coverage'], 'weak'),
      );

  final int index;
  final String question;
  final List<ExamMatchPage> matches;
  final double topScore;

  /// `strong` | `partial` | `weak`
  final String coverage;

  bool get covered => coverage != 'weak';

  String get coverageLabel => switch (coverage) {
    'strong' => 'Güçlü',
    'partial' => 'Kısmi',
    _ => 'Zayıf',
  };
}

/// Sınavda en çok çıkan sayfa (ağırlık yüzdesiyle).
class ExamHotspot {
  const ExamHotspot({
    this.docId = '',
    this.fileName = 'belge.pdf',
    this.pageNumber = 0,
    this.hits = 0,
    this.weightPct = 0,
    this.questionIndices = const [],
  });

  factory ExamHotspot.fromJson(Map<String, dynamic> json) => ExamHotspot(
    docId: _str(json['doc_id']),
    fileName: _str(json['file_name'], 'belge.pdf'),
    pageNumber: _int(json['page_number']),
    hits: _int(json['hits']),
    weightPct: _double(json['weight_pct']),
    questionIndices: _list(
      json['question_indices'],
    ).map((item) => _int(item)).toList(growable: false),
  );

  final String docId;
  final String fileName;
  final int pageNumber;
  final int hits;
  final double weightPct;
  final List<int> questionIndices;

  String get label =>
      pageNumber > 0 ? '$fileName, s. $pageNumber' : fileName;

  bool get canPreview => docId.isNotEmpty && pageNumber > 0;
}

/// Slaytlarda karşılığı zayıf kalan soru (çalışma boşluğu).
class ExamUncoveredQuestion {
  const ExamUncoveredQuestion({
    required this.index,
    required this.question,
    this.bestScore = 0,
    this.bestLabel = '',
  });

  factory ExamUncoveredQuestion.fromJson(Map<String, dynamic> json) =>
      ExamUncoveredQuestion(
        index: _int(json['index']),
        question: _str(json['question']),
        bestScore: _double(json['best_score']),
        bestLabel: _str(json['best_label']),
      );

  final int index;
  final String question;
  final double bestScore;
  final String bestLabel;
}

/// `POST /api/courses/{id}/exam-analyze` yanıtı.
class ExamAnalysis {
  const ExamAnalysis({
    required this.courseId,
    this.source = 'text',
    this.fileName = '',
    this.questionCount = 0,
    this.questionMatches = const [],
    this.hotspots = const [],
    this.uncoveredQuestions = const [],
    this.warnings = const [],
    this.durationMs = 0,
    this.coveredCount = 0,
    this.coveragePct = 0,
  });

  factory ExamAnalysis.fromJson(Map<String, dynamic> json) => ExamAnalysis(
    courseId: _str(json['course_id']),
    source: _str(json['source'], 'text'),
    fileName: _str(json['file_name']),
    questionCount: _int(json['question_count']),
    questionMatches: _list(json['question_matches'])
        .whereType<Map<String, dynamic>>()
        .map(ExamQuestionMatch.fromJson)
        .toList(growable: false),
    hotspots: _list(json['hotspots'])
        .whereType<Map<String, dynamic>>()
        .map(ExamHotspot.fromJson)
        .toList(growable: false),
    uncoveredQuestions: _list(json['uncovered_questions'])
        .whereType<Map<String, dynamic>>()
        .map(ExamUncoveredQuestion.fromJson)
        .toList(growable: false),
    warnings: _list(json['warnings']).map((item) => _str(item)).toList(),
    durationMs: _int(json['duration_ms']),
    coveredCount: _int(json['covered_count']),
    coveragePct: _double(json['coverage_pct']),
  );

  final String courseId;

  /// `pdf` | `text`
  final String source;
  final String fileName;
  final int questionCount;
  final List<ExamQuestionMatch> questionMatches;
  final List<ExamHotspot> hotspots;
  final List<ExamUncoveredQuestion> uncoveredQuestions;
  final List<String> warnings;
  final int durationMs;
  final int coveredCount;
  final double coveragePct;

  bool get hasResults => questionCount > 0;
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
    this.engine = '',
    this.provider = '',
    this.model = '',
    this.fallbackUsed = false,
    this.fallbackReason = '',
  });

  factory NoteStageEvent.fromJson(Map<String, dynamic> json) => NoteStageEvent(
    stage: _str(json['stage']),
    message: _str(json['message']),
    progress: _double(json['progress']).clamp(0.0, 1.0),
    index: json['index'] == null ? null : _int(json['index']),
    total: json['total'] == null ? null : _int(json['total']),
    engine: _str(json['engine']),
    provider: _str(json['provider']),
    model: _str(json['model']),
    fallbackUsed: json['fallback_used'] == true,
    fallbackReason: _str(json['fallback_reason']),
  );

  final String stage;
  final String message;
  final double progress;
  final int? index;
  final int? total;

  /// Aşamanın koştuğu motor; sunucu her `stage` olayında gönderir.
  /// Rozet böylece ilk yüzdeden itibaren gösterilebilir.
  final String engine;
  final String provider;
  final String model;
  final bool fallbackUsed;
  final String fallbackReason;

  /// Sunucunun ayrıntılı ilerleme metni varsa o, yoksa aşama adı gösterilir.
  /// (Eskiden yalnızca `label` kullanılıyordu; "%5 · Kaynaklar taranıyor"
  /// ekranı uzun sıkıştırma/özetleme turlarında donmuş gibi görünüyordu.)
  String get displayLabel => message.isNotEmpty ? message : label;

  String get label => switch (stage) {
    'mapping' => 'Kaynaklar taranıyor',
    'condense' => 'Uzun bölümler sıkıştırılıyor',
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
    this.engine = '',
    this.provider = '',
    this.fallbackUsed = false,
    this.fallbackReason = '',
  });

  factory NoteDoneEvent.fromJson(Map<String, dynamic> json) {
    final rawNote = json['note'];
    return NoteDoneEvent(
      title: _str(json['title']),
      charCount: _int(json['char_count']),
      model: _str(json['model']),
      note: rawNote is Map<String, dynamic> ? Note.fromJson(rawNote) : null,
      warnings: _list(json['warnings']).map((item) => _str(item)).toList(),
      engine: _str(json['engine']),
      provider: _str(json['provider']),
      fallbackUsed: json['fallback_used'] == true,
      fallbackReason: _str(json['fallback_reason']),
    );
  }

  final String title;
  final int charCount;
  final String model;
  final Note? note;
  final List<String> warnings;

  /// Son çağrının arka ucu: `cloud` / `offline`.
  final String engine;
  final String provider;
  final bool fallbackUsed;
  final String fallbackReason;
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
    this.llmMode = '',
    this.cloudEnabled = false,
  });

  factory ChatMetaEvent.fromJson(Map<String, dynamic> json) => ChatMetaEvent(
    model: _str(json['model']),
    sessionId: json['session_id']?.toString(),
    retrievedChunks: _int(json['retrieved_chunks']),
    llmMode: _str(json['llm_mode']),
    cloudEnabled: json['cloud'] == true,
  );

  final String model;
  final String? sessionId;
  final int retrievedChunks;

  /// `auto` / `cloud` / `offline` (akış başında sunucunun etkin modu).
  final String llmMode;
  final bool cloudEnabled;

  /// Akış başında gösterilebilecek motor etiketi.
  String get engine {
    if (llmMode == 'offline') {
      return 'offline';
    }
    if (cloudEnabled) {
      return 'cloud';
    }
    return 'offline';
  }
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
    this.engine = '',
    this.provider = '',
    this.fallbackUsed = false,
    this.fallbackReason = '',
  });

  factory ChatDoneEvent.fromJson(Map<String, dynamic> json) => ChatDoneEvent(
    sessionId: _str(json['session_id']),
    latencyMs: _int(json['latency_ms']),
    grounded: json['grounded'] != false,
    citations: Citation.listFrom(json['citations']),
    model: _str(json['model']),
    engine: _str(json['engine']),
    provider: _str(json['provider']),
    fallbackUsed: json['fallback_used'] == true,
    fallbackReason: _str(json['fallback_reason']),
  );

  final String sessionId;
  final int latencyMs;
  final bool grounded;
  final List<Citation> citations;
  final String model;

  /// Son yanıtı üreten arka uç: `cloud` / `offline`.
  final String engine;
  final String provider;
  final bool fallbackUsed;
  final String fallbackReason;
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
