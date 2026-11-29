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
  _FakeApi({required this.online}) : super(baseUrl: 'http://offline.test');

  final bool online;
  final List<({String cardId, int quality})> reviewCalls = [];

  @override
  Future<ReviewResult> reviewFlashcard(
    String cardId, {
    required int quality,
  }) async {
    if (!online) {
      throw ApiException.network();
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
}
