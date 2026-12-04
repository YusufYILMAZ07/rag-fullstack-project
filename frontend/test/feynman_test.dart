import 'package:drift/native.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/date_symbol_data_local.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/data/local/app_database.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';
import 'package:rag_frontend/data/repositories/feynman_repository.dart';
import 'package:rag_frontend/features/study/widgets/feynman_view.dart';
import 'package:rag_frontend/providers/app_providers.dart';

/// Sunucu yerine geçen sahte istemci: değerlendirme sonucu ve geçmişi döndürür.
class _FakeFeynmanApi extends ApiClient {
  _FakeFeynmanApi({
    this.history = const [],
    this.failWith,
    this.offline = false,
  }) : super(baseUrl: 'http://offline.test');

  static final _result = FeynmanEvaluation(
    id: 'e-new',
    courseId: 'c1',
    topic: 'Türev',
    explanation: 'Türev, bir fonksiyonun anlık değişim oranıdır.',
    score: 78,
    mastery: MasteryLevels.proficient,
    masteryLabelOverride: 'İyi',
    feedback: 'Tanım doğru; zincir kuralını atladın.',
    missingPoints: const ['Zincir kuralı'],
    misconceptions: const [
      Misconception(
        misconception: 'Türev sadece polinomlarda alınır',
        correction: 'Türev her sürekli fonksiyonda tanımlıdır',
        severity: 'high',
      ),
    ],
    followUpQuestion: 'Zincir kuralını bir örnekle açıklar mısın?',
    citations: const [
      Citation(
        docId: 'd1',
        fileName: 'analiz.pdf',
        pageNumber: 3,
        chunkId: 'k1',
        snippet: "f'(x) = lim (f(x+h)-f(x))/h",
        score: 0.82,
      ),
    ],
    retrievedChunks: 4,
    model: 'qwen2.5:3b',
    engine: 'ollama',
    latencyMs: 900,
    createdAt: DateTime.utc(2026, 1, 2, 10),
  );

  List<FeynmanEvaluation> history;
  ApiException? failWith;
  int? deleteStatus;
  bool offline;

  final List<({String courseId, String topic, String explanation})>
  evaluateCalls = [];
  final List<String> deleted = [];

  @override
  Future<bool> isAlive({
    Duration timeout = const Duration(seconds: 4),
  }) async => !offline;

  @override
  Future<HealthStatus> health() async => throw ApiException.network();

  @override
  Future<FeynmanEvaluation> evaluateFeynman({
    required String courseId,
    required String topic,
    required String explanation,
    int? topK,
    Duration timeout = const Duration(minutes: 3),
  }) async {
    final error = failWith;
    if (error != null) {
      throw error;
    }
    evaluateCalls.add((
      courseId: courseId,
      topic: topic,
      explanation: explanation,
    ));
    return FeynmanEvaluation(
      id: _result.id,
      courseId: courseId,
      topic: topic,
      explanation: explanation,
      score: _result.score,
      mastery: _result.mastery,
      masteryLabelOverride: _result.masteryLabelOverride,
      feedback: _result.feedback,
      missingPoints: _result.missingPoints,
      misconceptions: _result.misconceptions,
      followUpQuestion: _result.followUpQuestion,
      citations: _result.citations,
      retrievedChunks: _result.retrievedChunks,
      model: _result.model,
      engine: _result.engine,
      latencyMs: _result.latencyMs,
      createdAt: _result.createdAt,
    );
  }

  @override
  Future<List<FeynmanEvaluation>> feynmanHistory(
    String courseId, {
    int limit = 20,
  }) async {
    final error = failWith;
    if (error != null) {
      throw error;
    }
    return history;
  }

  @override
  Future<void> deleteFeynmanSession(String sessionId) async {
    final status = deleteStatus;
    if (status != null) {
      throw ApiException.fromHttp(status, '{"error":{"message":"yok"}}');
    }
    deleted.add(sessionId);
  }
}

FeynmanEvaluation _session(String id, {int score = 70}) => FeynmanEvaluation(
  id: id,
  courseId: 'c1',
  topic: 'İntegral',
  explanation: 'İntegral, alan hesabıdır.',
  score: score,
  mastery: MasteryLevels.fromScore(score),
  createdAt: DateTime.utc(2026, 1, 1, 9),
);

void main() {
  setUpAll(() => initializeDateFormatting('tr_TR'));

  group('FeynmanEvaluation JSON', () {
    test('puan, rozet, eksikler, yanılgılar ve atıflar çözülür', () {
      final evaluation = FeynmanEvaluation.fromJson({
        'id': 'e1',
        'course_id': 'c1',
        'topic': 'Türev',
        'explanation': 'Anlık değişim oranı.',
        'score': 72,
        'mastery': 'proficient',
        'mastery_label': 'İyi',
        'feedback': 'Fena değil.',
        'missing_points': ['Zincir kuralı', ''],
        'misconceptions': [
          {
            'misconception': 'Türev her yerde vardır',
            'correction': 'Süreklilik gerekir',
            'severity': 'high',
          },
        ],
        'follow_up_question': 'Neden süreklilik gerekir?',
        'citations': [
          {
            'doc_id': 'd1',
            'file_name': 'analiz.pdf',
            'page_number': 3,
            'chunk_id': 'k1',
            'snippet': 'f(x)',
            'score': 0.8,
          },
        ],
        'retrieved_chunks': 4,
        'fallback_used': true,
        'fallback_reason': 'timeout',
        'latency_ms': 1200,
        'created_at': '2026-01-02T10:00:00Z',
      });

      expect(evaluation.mastery, MasteryLevels.proficient);
      expect(evaluation.masteryLabel, 'İyi');
      expect(evaluation.missingPoints, ['Zincir kuralı']);
      expect(evaluation.misconceptions.single.severity, 'high');
      expect(evaluation.misconceptions.single.severityLabel, 'Yüksek');
      expect(evaluation.citations.single.pageNumber, 3);
      expect(evaluation.followUpQuestion, 'Neden süreklilik gerekir?');
      expect(evaluation.passed, isTrue);
      expect(evaluation.severeMisconceptionCount, 1);
      expect(evaluation.fallbackUsed, isTrue);
      expect(evaluation.createdAt.toUtc(), DateTime.utc(2026, 1, 2, 10));
    });

    test('sunucu rozet göndermezse puan eşiklerinden hesaplanır', () {
      expect(MasteryLevels.fromScore(90), MasteryLevels.mastered);
      expect(MasteryLevels.fromScore(85), MasteryLevels.mastered);
      expect(MasteryLevels.fromScore(84), MasteryLevels.proficient);
      expect(MasteryLevels.fromScore(65), MasteryLevels.proficient);
      expect(MasteryLevels.fromScore(64), MasteryLevels.developing);
      expect(MasteryLevels.fromScore(40), MasteryLevels.developing);
      expect(MasteryLevels.fromScore(39), MasteryLevels.beginner);

      final evaluation = FeynmanEvaluation.fromJson({
        'id': 'e2',
        'course_id': 'c1',
        'topic': 'Limit',
        'explanation': 'Yaklaşma.',
        'score': 88,
      });

      expect(evaluation.mastery, MasteryLevels.mastered);
      expect(evaluation.masteryLabel, 'Ustalaştı');
      expect(evaluation.passed, isTrue);
      expect(evaluation.misconceptions, isEmpty);
    });
  });

  group('FeynmanRepository', () {
    late AppDatabase db;

    setUp(() => db = AppDatabase(NativeDatabase.memory()));
    tearDown(() async => db.close());

    test('değerlendirme yerel geçmişe yazılır ve eksiksiz çözülür', () async {
      final api = _FakeFeynmanApi();
      final repository = FeynmanRepository(db: db, api: api);

      final result = await repository.evaluate(
        courseId: 'c1',
        topic: 'Türev',
        explanation: 'Türev anlık değişim oranıdır; örneğin hız.',
      );

      expect(result.score, 78);
      expect(api.evaluateCalls.single.courseId, 'c1');

      final cached = (await repository.watchHistory('c1').first).single;
      expect(cached.id, 'e-new');
      expect(cached.masteryLabel, 'İyi');
      expect(cached.missingPoints, ['Zincir kuralı']);
      expect(cached.misconceptions.single.severity, 'high');
      expect(cached.citations.single.fileName, 'analiz.pdf');
      expect(cached.citations.single.pageNumber, 3);
      expect(cached.followUpQuestion, contains('Zincir kuralını'));
      expect(cached.retrievedChunks, 4);
      expect(cached.latencyMs, 900);
    });

    test('refresh sunucu geçmişiyle eşitler, eskileri düşürür', () async {
      final api = _FakeFeynmanApi(
        history: [_session('e1'), _session('e2', score: 40)],
      );
      final repository = FeynmanRepository(db: db, api: api);

      await repository.refresh('c1');
      expect(
        (await repository.watchHistory('c1').first).map((item) => item.id),
        containsAll(<String>['e1', 'e2']),
      );

      api.history = [_session('e2', score: 55)];
      await repository.refresh('c1');

      final cached = await repository.watchHistory('c1').first;
      expect(cached.map((item) => item.id), ['e2']);
      expect(cached.single.score, 55);
      expect(cached.single.mastery, MasteryLevels.developing);
    });

    test('çevrimdışıyken puanlama denenmez, hata yükselir', () async {
      final api = _FakeFeynmanApi(failWith: ApiException.network());
      final repository = FeynmanRepository(db: db, api: api);

      await expectLater(
        repository.evaluate(
          courseId: 'c1',
          topic: 'Türev',
          explanation: 'Anlık değişim oranı.',
        ),
        throwsA(isA<ApiException>()),
      );
      expect(await repository.watchHistory('c1').first, isEmpty);
    });

    test('silme yerel kaydı düşürür, 404 yutulur, diğer hata yükselir', () async {
      final api = _FakeFeynmanApi();
      final repository = FeynmanRepository(db: db, api: api);
      await repository.evaluate(
        courseId: 'c1',
        topic: 'Türev',
        explanation: 'Anlık değişim oranı.',
      );

      api.deleteStatus = 404;
      await repository.delete('e-new');
      expect(await repository.watchHistory('c1').first, isEmpty);
      expect(api.deleted, isEmpty);

      await repository.evaluate(
        courseId: 'c1',
        topic: 'Türev',
        explanation: 'Anlık değişim oranı.',
      );
      api.deleteStatus = 500;
      await expectLater(
        repository.delete('e-new'),
        throwsA(isA<ApiException>()),
      );
      expect(await repository.watchHistory('c1').first, hasLength(1));

      api.deleteStatus = null;
      await repository.delete('e-new');
      expect(api.deleted, ['e-new']);
      expect(await repository.watchHistory('c1').first, isEmpty);
    });
  });

  testWidgets('değerlendirme sonucu, kanıt ve geçmiş arayüzde görünür', (
    tester,
  ) async {
    final db = AppDatabase(NativeDatabase.memory());
    addTearDown(db.close);
    final api = _FakeFeynmanApi();

    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1200, 2400);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          databaseProvider.overrideWithValue(db),
          apiClientProvider.overrideWithValue(api),
        ],
        child: const MaterialApp(
          home: Scaffold(body: FeynmanView(courseId: 'c1')),
        ),
      ),
    );
    // SyncController bağlantı durumunu mikro görevde tazeler.
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.textContaining('Henüz değerlendirme yok'), findsOneWidget);
    expect(find.byKey(const Key('feynman-result')), findsNothing);

    await tester.enterText(find.byKey(const Key('feynman-topic')), 'Türev');
    await tester.enterText(
      find.byKey(const Key('feynman-explanation')),
      'Türev bir fonksiyonun anlık değişim oranıdır; örneğin hız.',
    );
    await tester.ensureVisible(find.byKey(const Key('feynman-submit')));
    await tester.tap(find.byKey(const Key('feynman-submit')));
    for (var i = 0; i < 4; i++) {
      await tester.pump(const Duration(milliseconds: 50));
    }

    expect(api.evaluateCalls.single.courseId, 'c1');
    expect(api.evaluateCalls.single.topic, 'Türev');
    expect(find.byKey(const Key('feynman-result')), findsOneWidget);
    expect(find.byKey(const Key('feynman-score')), findsOneWidget);
    expect(find.text('78'), findsWidgets);
    expect(find.text('İyi'), findsWidgets);
    expect(find.text('Zincir kuralı'), findsOneWidget);
    expect(find.text('Türev sadece polinomlarda alınır'), findsOneWidget);
    expect(find.text('Yüksek'), findsOneWidget);
    expect(find.textContaining('Sokratik takip sorusu'), findsOneWidget);
    expect(find.textContaining('analiz.pdf'), findsWidgets);

    // Geçmiş listesi yerel önbellekten anında beslenir.
    expect(find.byKey(const Key('feynman-history-e-new')), findsOneWidget);

    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 1));
  });

  testWidgets('çevrimdışıyken puanlama engellenir, geçmiş okunur', (
    tester,
  ) async {
    final db = AppDatabase(NativeDatabase.memory());
    addTearDown(db.close);
    await FeynmanRepository(
      db: db,
      api: _FakeFeynmanApi(),
    ).evaluate(courseId: 'c1', topic: 'Türev', explanation: 'Anlık değişim.');
    final api = _FakeFeynmanApi(offline: true);

    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1200, 2400);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          databaseProvider.overrideWithValue(db),
          apiClientProvider.overrideWithValue(api),
        ],
        child: const MaterialApp(
          home: Scaffold(body: FeynmanView(courseId: 'c1')),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.byKey(const Key('feynman-history-e-new')), findsOneWidget);

    await tester.enterText(find.byKey(const Key('feynman-topic')), 'Türev');
    await tester.enterText(
      find.byKey(const Key('feynman-explanation')),
      'Türev bir fonksiyonun anlık değişim oranıdır.',
    );
    await tester.ensureVisible(find.byKey(const Key('feynman-submit')));
    await tester.tap(find.byKey(const Key('feynman-submit')));
    await tester.pump();

    expect(api.evaluateCalls, isEmpty);
    expect(
      find.textContaining('bağlantı kurulunca tekrar deneyin'),
      findsOneWidget,
    );

    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 1));
  });
}


