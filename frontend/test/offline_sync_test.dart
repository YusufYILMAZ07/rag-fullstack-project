import 'package:drift/drift.dart' show Value;
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/data/local/app_database.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';
import 'package:rag_frontend/data/repositories/note_repository.dart';
import 'package:rag_frontend/data/repositories/study_repository.dart';

/// Ağ yokken her isteği reddeden, çevrimiçiyken SM-2 sonucu döndüren sahte API.
class _FakeApi extends ApiClient {
  _FakeApi({
    this.online = false,
    this.failReviews = false,
    this.reviewFailsWith404 = false,
    this.reviewDelay,
    this.serverCards = const [],
  }) : super(baseUrl: 'http://offline.test');

  bool online;
  bool failReviews;
  bool reviewFailsWith404;
  Duration? reviewDelay;
  List<Flashcard> serverCards;
  final List<({String cardId, int quality})> reviewCalls = [];
  final List<({int limit, int offset})> quizCalls = [];

  @override
  Future<ReviewResult> reviewFlashcard(
    String cardId, {
    required int quality,
  }) async {
    final delay = reviewDelay;
    if (delay != null) {
      await Future<void>.delayed(delay);
    }
    if (!online || failReviews) {
      throw ApiException.network();
    }
    if (reviewFailsWith404) {
      throw ApiException.fromHttp(404, '{"error":{"message":"yok"}}');
    }
    reviewCalls.add((cardId: cardId, quality: quality));
    return ReviewResult(
      id: cardId,
      easeFactor: 2.6,
      intervalDays: 1,
      repetitions: 1,
      dueAt: DateTime.now().toUtc().add(const Duration(days: 1)),
    );
  }

  @override
  Future<List<Flashcard>> courseFlashcards(String courseId) async {
    if (!online) {
      throw ApiException.network();
    }
    return serverCards;
  }

  @override
  Future<List<QuizQuestion>> courseQuiz(
    String courseId, {
    int limit = 20,
    int offset = 0,
  }) async {
    if (!online) {
      throw ApiException.network();
    }
    quizCalls.add((limit: limit, offset: offset));
    return const [];
  }
}

Future<void> _seed(AppDatabase db) async {
  final now = DateTime.now();
  await db.upsertCourses([
    LocalCoursesCompanion.insert(
      id: 'c1',
      name: 'Analiz',
      createdAt: now,
      updatedAt: now,
    ),
  ]);
  await db.upsertNotes([
    LocalNotesCompanion.insert(
      id: 'n1',
      courseId: 'c1',
      title: 'Türev Notu',
      style: NoteFormats.detailed,
      focus: NoteFocuses.concepts,
      markdown: Value('# Türev\n\nLimit tanımı.'),
      createdAt: now,
    ),
  ]);
  await db.replaceDocuments('c1', [
    LocalDocumentsCompanion.insert(
      id: 'd1',
      courseId: 'c1',
      filename: 'analiz.pdf',
      createdAt: now,
    ),
  ]);
  await db.upsertFlashcards([
    LocalFlashcardsCompanion.insert(
      id: 'f1',
      courseId: 'c1',
      front: 'Türev nedir?',
      back: 'Anlık değişim oranı.',
      dueAt: now.subtract(const Duration(minutes: 1)),
    ),
  ]);
}

void main() {
  late AppDatabase db;

  setUp(() {
    db = AppDatabase(NativeDatabase.memory());
  });

  tearDown(() async {
    await db.close();
  });

  test('çevrimdışı not ve kart okunur, puan kuyruğa eklenir', () async {
    await _seed(db);
    final offline = _FakeApi(online: false);

    final notes = NoteRepository(db: db, api: offline);
    final localNotes = await notes.watchNotes('c1').first;
    expect(localNotes, hasLength(1));
    expect(localNotes.single.title, 'Türev Notu');
    expect(localNotes.single.markdown, contains('Limit tanımı'));

    final study = StudyRepository(db: db, api: offline);
    final reviewed = await study.review('f1', 4);

    expect(reviewed.repetitions, 1);
    expect(reviewed.intervalDays, 1);
    expect(reviewed.easeFactor, closeTo(2.5, 0.001));
    expect(await db.pendingReviewCount(), 1);

    // Bir gün sonrasına ertelendi: hemen due listesinde görünmemeli.
    final dueNow = await db.dueFlashcards('c1');
    expect(dueNow, isEmpty);
  });

  test('çevrimiçi olunca bekleyen tekrarlar sunucuya gönderilip silinir', () async {
    await _seed(db);
    final offline = _FakeApi(online: false);
    await StudyRepository(db: db, api: offline).review('f1', 4);
    expect(await db.pendingReviewCount(), 1);

    final online = _FakeApi(online: true);
    final synced = await StudyRepository(db: db, api: online).syncPending();

    expect(synced, 1);
    expect(await db.pendingReviewCount(), 0);
    expect(online.reviewCalls.single.cardId, 'f1');
    expect(online.reviewCalls.single.quality, 4);

    final card = await db.flashcardById('f1');
    expect(card, isNotNull);
    expect(card!.easeFactor, closeTo(2.6, 0.0001));
    expect(card.repetitions, 1);
    expect(card.intervalDays, 1);
  });

  test('ders özeti yerel belge/not/tekrar sayılarını ve tarihleri döndürür', () async {
    await _seed(db);

    final courses = await db.watchCourseSummaries().first;

    expect(courses, hasLength(1));
    final course = courses.single;
    expect(course.name, 'Analiz');
    expect(course.documentCount, 1);
    expect(course.noteCount, 1);
    expect(course.dueCount, 1);
    expect(course.createdAt.year, greaterThan(2020));
    expect(course.createdAt.difference(DateTime.now()).abs().inMinutes, lessThan(5));
  });

  test('aynı kart iki kez puanlanınca iki kuyruk satırı oluşur', () async {
    await _seed(db);
    final api = _FakeApi(online: false);
    final study = StudyRepository(db: db, api: api);

    await study.review('f1', 1);
    await study.review('f1', 1);

    expect(await db.pendingReviewCount(), 2);
  });

  test('çevrimiçi puan yalnızca kendi pendingId satırını siler', () async {
    await _seed(db);
    await StudyRepository(db: db, api: _FakeApi()).review('f1', 3);
    expect(await db.pendingReviewCount(), 1);

    final online = _FakeApi(online: true);
    await StudyRepository(db: db, api: online).review('f1', 5);

    final rows = await db.pendingReviewRows();
    expect(rows, hasLength(1));
    expect(rows.single.quality, 3, reason: 'Eski kuyruk puanı korunmalı.');
    expect(online.reviewCalls.single.quality, 5);
  });

  test('eşzamanlı syncPending çağrıları tek kez gönderir', () async {
    await _seed(db);
    await StudyRepository(db: db, api: _FakeApi()).review('f1', 4);

    final online = _FakeApi(
      online: true,
      reviewDelay: const Duration(milliseconds: 50),
    );
    final study = StudyRepository(db: db, api: online);

    final results = await Future.wait([
      study.syncPending(),
      study.syncPending(),
      study.syncPending(),
    ]);

    expect(results, [1, 1, 1]);
    expect(online.reviewCalls, hasLength(1));
    expect(await db.pendingReviewCount(), 0);
  });

  test('refresh bekleyen kartın yerel SM-2 durumunu ezmez', () async {
    await _seed(db);
    await StudyRepository(db: db, api: _FakeApi()).review('f1', 4);
    final localBefore = await db.flashcardById('f1');
    expect(localBefore!.repetitions, 1);

    final api = _FakeApi(
      online: true,
      failReviews: true,
      serverCards: [
        Flashcard(
          id: 'f1',
          courseId: 'c1',
          front: 'Türev nedir?',
          back: 'Anlık değişim oranı.',
          repetitions: 9,
          intervalDays: 30,
          easeFactor: 2.9,
          dueAt: DateTime.now().toUtc().add(const Duration(days: 30)),
        ),
      ],
    );
    await StudyRepository(db: db, api: api).refresh('c1');

    final localAfter = await db.flashcardById('f1');
    expect(localAfter!.repetitions, 1);
    expect(localAfter.intervalDays, 1);
    expect(localAfter.dueAt.difference(DateTime.now()).inHours, lessThan(30));
    expect(await db.pendingReviewCount(), 1);
    expect(api.quizCalls.single.limit, 200);
    expect(api.quizCalls.single.offset, 0);
  });

  test('404 dönen kartın kuyruk satırı düşürülür', () async {
    await _seed(db);
    await StudyRepository(db: db, api: _FakeApi()).review('f1', 4);
    final api = _FakeApi(online: true, reviewFailsWith404: true);

    final synced = await StudyRepository(db: db, api: api).syncPending();

    expect(synced, 0);
    expect(await db.pendingReviewCount(), 0);
    expect(api.reviewCalls, isEmpty);
  });

  test('5 başarısız denemeden sonra kuyruk satırı düşürülür', () async {
    await _seed(db);
    final study = StudyRepository(db: db, api: _FakeApi());
    await study.review('f1', 4);

    // `review()` çevrimdışıyken ilk başarısız gönderimi de sayar: kuyruk satırı
    // 1 denemeyle açılır, sonraki denemeler bunun üzerine eklenir.
    expect((await db.pendingReviewRows()).single.attempts, 1);

    for (var expected = 2; expected <= 4; expected++) {
      await study.syncPending();
      final rows = await db.pendingReviewRows();
      expect(rows, hasLength(1));
      expect(rows.single.attempts, expected);
      expect(rows.single.lastError, isNotNull);
    }

    // 5. başarısız denemede satır kuyruktan düşürülür (sonsuz yeniden deneme yok).
    await study.syncPending();
    expect(await db.pendingReviewCount(), 0);
  });

  test('due_count sabit değil, her sorguda SQLite saatinden hesaplanır', () async {
    await _seed(db);
    expect((await db.watchCourseSummaries().first).single.dueCount, 1);

    await db.updateCardSchedule(
      cardId: 'f1',
      easeFactor: 2.5,
      intervalDays: 1,
      repetitions: 1,
      dueAt: DateTime.now().toUtc().add(const Duration(days: 1)),
    );
    expect((await db.watchCourseSummaries().first).single.dueCount, 0);

    await db.upsertFlashcards([
      LocalFlashcardsCompanion.insert(
        id: 'f2',
        courseId: 'c1',
        front: 'İntegral nedir?',
        back: 'Alan hesabı.',
        dueAt: DateTime.now().toUtc().subtract(const Duration(hours: 1)),
      ),
    ]);
    expect((await db.watchCourseSummaries().first).single.dueCount, 1);
  });
}
