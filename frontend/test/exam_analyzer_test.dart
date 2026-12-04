import 'dart:convert';
import 'dart:typed_data';

import 'package:drift/native.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/data/local/app_database.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';
import 'package:rag_frontend/features/chat/widgets/pdf_page_preview_dialog.dart';
import 'package:rag_frontend/features/study/widgets/exam_analyzer_view.dart';
import 'package:rag_frontend/providers/app_providers.dart';

/// 8x8 beyaz PNG: `Image.memory` gerçekten çözülsün diye geçerli baytlar.
const String _pngBase64 =
    'iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAD0lEQVR42mP4jwMwDC0JALoev0GJ'
    '6La7AAAAAElFTkSuQmCC';

final Uint8List _pngBytes = base64Decode(_pngBase64);

/// Sunucunun `exam-analyze` yanıtı (özet + sıcak sayfalar + eşleşmeler).
const Map<String, dynamic> _analysisJson = {
  'course_id': 'course-1',
  'source': 'text',
  'file_name': '',
  'question_count': 3,
  'question_matches': [
    {
      'index': 1,
      'question': 'Türevin tanımını limit ile açıklayınız.',
      'coverage': 'strong',
      'coverage_label': 'Güçlü',
      'covered': true,
      'top_score': 0.032,
      'matches': [
        {
          'doc_id': 'doc-1',
          'file_name': 'analiz.pdf',
          'page_number': 3,
          'chunk_id': 'c-3',
          'score': 0.032,
          'snippet': 'Türev, bir fonksiyonun anlık değişim hızıdır.',
          'label': 'analiz.pdf, s. 3',
          'can_preview': true,
        },
      ],
    },
    {
      'index': 2,
      'question': 'Belirli integralin alan yorumunu yazınız.',
      'coverage': 'weak',
      'coverage_label': 'Zayıf',
      'covered': false,
      'top_score': 0.004,
      'matches': <Map<String, dynamic>>[],
    },
  ],
  'hotspots': [
    {
      'doc_id': 'doc-1',
      'file_name': 'analiz.pdf',
      'page_number': 3,
      'hits': 2,
      'weight_pct': 66.7,
      'question_indices': [1, 2],
      'label': 'analiz.pdf, s. 3',
      'can_preview': true,
    },
    {
      'doc_id': 'doc-1',
      'file_name': 'analiz.pdf',
      'page_number': 9,
      'hits': 1,
      'weight_pct': 33.3,
      'question_indices': [2],
      'label': 'analiz.pdf, s. 9',
      'can_preview': true,
    },
  ],
  'uncovered_questions': [
    {
      'index': 2,
      'question': 'Belirli integralin alan yorumunu yazınız.',
      'best_score': 0.004,
      'best_label': 'analiz.pdf, s. 9',
    },
  ],
  'warnings': ['Sınav 3 soru içeriyor; ilk 2 soru analiz edildi.'],
  'duration_ms': 420,
  'covered_count': 1,
  'coverage_pct': 33.3,
};

/// Ağa çıkmayan istemci: analiz yanıtını, sağlık durumunu ve sayfa PNG'sini
/// taklit eder. Çağrılan parametreler testte doğrulanır.
class _FakeExamApi extends ApiClient {
  _FakeExamApi({
    this.failure,
    Map<String, dynamic> json = _analysisJson,
  }) : _json = json,
       super(baseUrl: 'http://exam.test');

  final Object? failure;
  final Map<String, dynamic> _json;

  String? lastPdfPath;
  String lastQuestionsText = '';
  int calls = 0;
  final List<({String documentId, int page, String quote})> pageCalls =
      <({String documentId, int page, String quote})>[];

  @override
  Future<bool> isAlive({Duration timeout = const Duration(seconds: 4)}) async =>
      true;

  @override
  Future<HealthStatus> health() async => HealthStatus.fromJson({
    'status': 'ok',
    'app': 'Test',
    'version': '1.0',
    'models': {'llm': 'qwen2.5:3b', 'embedding': 'bge-m3'},
    'components': const <Map<String, dynamic>>[],
    'settings': {'llm_mode': 'smart'},
    'telemetry': {
      'local_calls': 3,
      'cloud_calls': 1,
      'fallback_calls': 0,
      'total_calls': 4,
      'local_ratio_pct': 75.0,
      'cloud_ratio_pct': 25.0,
      'avg_local_ms': 300,
      'avg_cloud_ms': 900,
      'last_policy': 'smart: kısa istek → yerel',
    },
  });

  @override
  Future<ExamAnalysis> analyzeExam(
    String courseId, {
    String? pdfPath,
    String questionsText = '',
    List<String> documentIds = const [],
    int maxQuestions = 40,
    Duration timeout = const Duration(minutes: 2),
  }) async {
    calls += 1;
    lastPdfPath = pdfPath;
    lastQuestionsText = questionsText;
    final error = failure;
    if (error != null) {
      throw error;
    }
    return ExamAnalysis.fromJson(_json);
  }

  @override
  Future<Uint8List> fetchPagePreview(
    String documentId,
    int pageNumber, {
    String? quote,
    int dpi = 130,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    pageCalls.add((documentId: documentId, page: pageNumber, quote: quote ?? ''));
    return _pngBytes;
  }
}

Future<void> _pumpView(WidgetTester tester, ApiClient api) async {
  // İçerik uzun: tüm kartlar (sıcak noktalar + eşleşmeler) tek ekrana sığsın.
  tester.view.physicalSize = const Size(1400, 2600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  // Gerçek `drift` veritabanı yerine bellek içi: `SyncController` bekleyen
  // tekrar sayısını okurken diske dokunmaz ve uyarı üretmez.
  final database = AppDatabase(NativeDatabase.memory());
  addTearDown(database.close);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        databaseProvider.overrideWithValue(database),
        apiClientProvider.overrideWithValue(api),
      ],
      child: const MaterialApp(
        home: Scaffold(body: ExamAnalyzerView(courseId: 'course-1')),
      ),
    ),
  );
  // `SyncController` mikro görevde çevrimiçi durumu tazeler; tarayıcı
  // düğmesinin pasif kalmaması için bu turu bekleriz.
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 50));
}

/// Test sonunda ağacı kaldırır: `SyncController` zamanlayıcısı temizlenir.
Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump();
}

Future<void> _analyze(WidgetTester tester, String text) async {
  await tester.enterText(find.byKey(const Key('exam-questions')), text);
  await tester.tap(find.byKey(const Key('exam-analyze-button')));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 50));
}


void main() {
  group('ExamAnalysis ayrıştırma', () {
    test('sıcak sayfalar, eşleşmeler ve kapsama okunur', () {
      final analysis = ExamAnalysis.fromJson(_analysisJson);

      expect(analysis.questionCount, 3);
      expect(analysis.coveredCount, 1);
      expect(analysis.coveragePct, closeTo(33.3, 0.01));
      expect(analysis.hotspots, hasLength(2));
      expect(analysis.hotspots.first.label, 'analiz.pdf, s. 3');
      expect(analysis.hotspots.first.weightPct, closeTo(66.7, 0.01));
      expect(analysis.hotspots.first.questionIndices, [1, 2]);

      final first = analysis.questionMatches.first;
      expect(first.covered, isTrue);
      expect(first.coverageLabel, 'Güçlü');
      expect(first.matches.first.canPreview, isTrue);
      expect(first.matches.first.label, 'analiz.pdf, s. 3');

      final second = analysis.questionMatches[1];
      expect(second.covered, isFalse);
      expect(second.coverageLabel, 'Zayıf');
      expect(second.matches, isEmpty);

      expect(analysis.uncoveredQuestions.single.index, 2);
      expect(analysis.uncoveredQuestions.single.bestLabel, 'analiz.pdf, s. 9');
      expect(analysis.warnings, hasLength(1));
      expect(analysis.durationMs, 420);
    });

    test('eksik alanlar güvenli varsayılanlara düşer', () {
      final analysis = ExamAnalysis.fromJson({'course_id': 'c'});

      expect(analysis.questionCount, 0);
      expect(analysis.hotspots, isEmpty);
      expect(analysis.coveragePct, 0);
      expect(analysis.hasResults, isFalse);
    });
  });

  group('ApiClient.analyzeExam', () {
    test('multipart gövdesi doğru yola ve alanlara gider', () async {
      late http.Request captured;
      final client = ApiClient(
        baseUrl: 'http://localhost:8000',
        httpClient: MockClient((request) async {
          captured = request;
          return http.Response.bytes(
            utf8.encode(jsonEncode(_analysisJson)),
            200,
            headers: {'content-type': 'application/json'},
          );
        }),
      );

      final analysis = await client.analyzeExam(
        'course-1',
        questionsText: '1. Türev nedir?',
        documentIds: const ['doc-1', 'doc-2'],
        maxQuestions: 12,
      );

      expect(captured.method, 'POST');
      expect(captured.url.path, '/api/courses/course-1/exam-analyze');
      final body = utf8.decode(captured.bodyBytes);
      expect(body, contains('questions_text'));
      expect(body, contains('1. Türev nedir?'));
      expect(body, contains('max_questions'));
      expect(body, contains('doc-1,doc-2'));
      expect(analysis.courseId, 'course-1');
      expect(analysis.hotspots.first.pageNumber, 3);
      client.close();
    });

    test('hata zarfını ApiException olarak yükseltir', () async {
      final client = ApiClient(
        baseUrl: 'http://localhost:8000',
        httpClient: MockClient(
          (request) async => http.Response(
            jsonEncode({
              'error': {
                'code': 'validation_error',
                'message': 'Sınav metninden soru çıkarılamadı.',
              },
            }),
            422,
            headers: {'content-type': 'application/json'},
          ),
        ),
      );

      await expectLater(
        client.analyzeExam('course-1', questionsText: 'x'),
        throwsA(
          isA<ApiException>().having(
            (error) => error.message,
            'message',
            contains('soru çıkarılamadı'),
          ),
        ),
      );
      client.close();
    });
  });

  group('ExamAnalyzerView', () {
    testWidgets('analiz sonucu sıcak noktaları ve eşleşmeleri gösterir', (
      tester,
    ) async {
      final api = _FakeExamApi();
      await _pumpView(tester, api);

      await _analyze(tester, '1. Türev nedir?\n2. İntegral nedir?');

      expect(api.calls, 1);
      expect(api.lastQuestionsText, contains('Türev'));
      expect(find.byKey(const Key('exam-result')), findsOneWidget);
      // Sıcak nokta başlığı ve ağırlık yüzdeleri.
      expect(find.textContaining('Sıcak Noktalar'), findsOneWidget);
      expect(find.byKey(const Key('exam-hotspot-3')), findsOneWidget);
      expect(find.text('%66.7'), findsOneWidget);
      expect(find.text('%33.3'), findsOneWidget);
      // Eşleşen sayfa tıklanabilir kanıt olarak listelenir.
      expect(find.byKey(const Key('exam-match-doc-1-3')), findsOneWidget);
      expect(find.text('analiz.pdf, s. 3'), findsWidgets);
      // Kapsanmayan soru ayrı bölümde.
      expect(find.textContaining('Karşılığı Zayıf'), findsOneWidget);
      expect(find.textContaining('Kapsama %33'), findsOneWidget);

      await _unmount(tester);
    });

    testWidgets('eşleşmeye dokununca vurgulu PDF kanıtı açılır', (
      tester,
    ) async {
      final api = _FakeExamApi();
      await _pumpView(tester, api);
      await _analyze(tester, '1. Türev nedir?');

      expect(find.byType(PdfPagePreviewDialog), findsNothing);
      await tester.tap(find.byKey(const Key('exam-match-doc-1-3')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.byType(PdfPagePreviewDialog), findsOneWidget);
      expect(find.text('analiz.pdf · Sayfa 3'), findsOneWidget);
      expect(api.pageCalls, hasLength(1));
      expect(api.pageCalls.single.documentId, 'doc-1');
      expect(api.pageCalls.single.page, 3);
      expect(api.pageCalls.single.quote, contains('Türev'));

      await _unmount(tester);
    });

    testWidgets('sıcak sayfa da görsel kanıt açar', (tester) async {
      final api = _FakeExamApi();
      await _pumpView(tester, api);
      await _analyze(tester, '1. Türev nedir?');

      await tester.tap(find.byKey(const Key('exam-hotspot-3')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.byType(PdfPagePreviewDialog), findsOneWidget);
      expect(api.pageCalls.single.page, 3);

      await _unmount(tester);
    });

    testWidgets('boş girişte doğrulama hatası gösterilir', (tester) async {
      final api = _FakeExamApi();
      await _pumpView(tester, api);

      await tester.tap(find.byKey(const Key('exam-analyze-button')));
      await tester.pump();

      expect(api.calls, 0);
      expect(find.textContaining('yapıştırın'), findsOneWidget);
      expect(find.byKey(const Key('exam-result')), findsNothing);

      await _unmount(tester);
    });

    testWidgets('API hatası kullanıcıya iletilir', (tester) async {
      final api = _FakeExamApi(
        failure: const ApiException('Sınav metninden soru çıkarılamadı.'),
      );
      await _pumpView(tester, api);

      await _analyze(tester, '1. Türev nedir?');

      expect(find.textContaining('soru çıkarılamadı'), findsOneWidget);
      expect(find.byKey(const Key('exam-result')), findsNothing);

      await _unmount(tester);
    });
  });
}

