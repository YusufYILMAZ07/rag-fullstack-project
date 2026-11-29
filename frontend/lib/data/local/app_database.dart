import 'package:drift/drift.dart';
import 'package:drift_flutter/drift_flutter.dart';

import '../models.dart';
import '../../core/sm2.dart';

part 'app_database.g.dart';

// ---------------------------------------------------------------------------
// Tablolar
// ---------------------------------------------------------------------------

@DataClassName('LocalCourse')
class LocalCourses extends Table {
  TextColumn get id => text()();
  TextColumn get name => text().withLength(min: 1, max: 200)();
  TextColumn get description => text().withDefault(const Constant(''))();
  DateTimeColumn get createdAt => dateTime()();
  DateTimeColumn get updatedAt => dateTime()();
  DateTimeColumn get syncedAt => dateTime().nullable()();

  @override
  Set<Column<Object>> get primaryKey => {id};
}

@DataClassName('LocalDocument')
class LocalDocuments extends Table {
  TextColumn get id => text()();
  TextColumn get courseId => text()();
  TextColumn get filename => text()();
  TextColumn get status => text().withDefault(const Constant('pending'))();
  IntColumn get pageCount => integer().withDefault(const Constant(0))();
  IntColumn get chunkCount => integer().withDefault(const Constant(0))();
  IntColumn get ocrPages => integer().withDefault(const Constant(0))();
  TextColumn get errorMessage => text().nullable()();
  DateTimeColumn get createdAt => dateTime()();

  @override
  Set<Column<Object>> get primaryKey => {id};
}

@DataClassName('LocalNote')
class LocalNotes extends Table {
  TextColumn get id => text()();
  TextColumn get courseId => text()();
  TextColumn get title => text()();
  TextColumn get style => text()();
  TextColumn get focus => text()();
  TextColumn get markdown => text().withDefault(const Constant(''))();
  DateTimeColumn get createdAt => dateTime()();

  @override
  Set<Column<Object>> get primaryKey => {id};
}

@DataClassName('LocalChatMessage')
class LocalChatMessages extends Table {
  TextColumn get id => text()();
  TextColumn get courseId => text()();
  TextColumn get sessionId => text()();
  TextColumn get role => text()();
  TextColumn get content => text()();
  TextColumn get citationsJson => text().withDefault(const Constant('[]'))();
  DateTimeColumn get createdAt => dateTime()();

  @override
  Set<Column<Object>> get primaryKey => {id};
}

@DataClassName('LocalFlashcard')
class LocalFlashcards extends Table {
  TextColumn get id => text()();
  TextColumn get courseId => text()();
  TextColumn get front => text()();
  TextColumn get back => text()();
  TextColumn get sourceRef => text().withDefault(const Constant(''))();
  IntColumn get repetitions => integer().withDefault(const Constant(0))();
  IntColumn get intervalDays => integer().withDefault(const Constant(0))();
  RealColumn get easeFactor => real().withDefault(const Constant(2.5))();
  DateTimeColumn get dueAt => dateTime()();

  @override
  Set<Column<Object>> get primaryKey => {id};
}

@DataClassName('LocalQuizQuestion')
class LocalQuizQuestions extends Table {
  TextColumn get id => text()();
  TextColumn get courseId => text()();
  TextColumn get question => text()();
  TextColumn get optionsJson => text()();
  IntColumn get correctIndex => integer().withDefault(const Constant(0))();
  TextColumn get explanation => text().withDefault(const Constant(''))();
  TextColumn get sourceRef => text().withDefault(const Constant(''))();
  DateTimeColumn get createdAt => dateTime()();

  @override
  Set<Column<Object>> get primaryKey => {id};
}

/// Çevrimdışı çözülen kart puanlarının senkron kuyruğu.
@DataClassName('PendingReview')
class PendingReviews extends Table {
  IntColumn get id => integer().autoIncrement()();
  TextColumn get flashcardId => text()();
  IntColumn get quality => integer()();
  DateTimeColumn get reviewedAt => dateTime()();
}

@DriftDatabase(
  tables: [
    LocalCourses,
    LocalDocuments,
    LocalNotes,
    LocalChatMessages,
    LocalFlashcards,
    LocalQuizQuestions,
    PendingReviews,
  ],
)
class AppDatabase extends _$AppDatabase {
  /// Testlerde `NativeDatabase.memory()` verilebilir; üretimde dosya tabanlı
  /// SQLite (drift_flutter) kullanılır.
  AppDatabase([QueryExecutor? executor])
    : super(executor ?? driftDatabase(name: 'offline_notes'));

  @override
  int get schemaVersion => 1;

  // -------------------------------------------------------------------------
  // Dersler
  // -------------------------------------------------------------------------

  /// Dersleri yerel belge/not/kart sayılarıyla birlikte canlı yayınlar.
  Stream<List<Course>> watchCourseSummaries() {
    final nowSeconds = DateTime.now().toUtc().millisecondsSinceEpoch ~/ 1000;
    return customSelect(
      '''
      SELECT c.id AS id, c.name AS name, c.description AS description,
             c.created_at AS created_at, c.updated_at AS updated_at,
             (SELECT COUNT(*) FROM local_documents d
                WHERE d.course_id = c.id) AS document_count,
             (SELECT COUNT(*) FROM local_notes n
                WHERE n.course_id = c.id) AS note_count,
             (SELECT COUNT(*) FROM local_flashcards f
                WHERE f.course_id = c.id AND f.due_at <= ?) AS due_count
      FROM local_courses c
      ORDER BY c.name COLLATE NOCASE ASC
      ''',
      variables: [Variable.withInt(nowSeconds)],
      readsFrom: {localCourses, localDocuments, localNotes, localFlashcards},
    ).watch().map(
      (rows) => rows
          .map(
            (row) => Course(
              id: row.read<String>('id'),
              name: row.read<String>('name'),
              description: row.read<String>('description'),
              createdAt: _fromStoredDate(row.read<int>('created_at')),
              updatedAt: _fromStoredDate(row.read<int>('updated_at')),
              documentCount: row.read<int>('document_count'),
              noteCount: row.read<int>('note_count'),
              dueCount: row.read<int>('due_count'),
            ),
          )
          .toList(growable: false),
    );
  }

  Future<void> upsertCourses(List<LocalCoursesCompanion> rows) async {
    if (rows.isEmpty) {
      return;
    }
    await batch((batch) {
      batch.insertAllOnConflictUpdate(localCourses, rows);
    });
  }

  Future<void> deleteCourseLocal(String courseId) async {
    await transaction(() async {
      final cardIds = await (select(
        localFlashcards,
      )..where((t) => t.courseId.equals(courseId))).map((t) => t.id).get();
      if (cardIds.isNotEmpty) {
        await (delete(
          pendingReviews,
        )..where((t) => t.flashcardId.isIn(cardIds))).go();
      }
      await (delete(
        localDocuments,
      )..where((t) => t.courseId.equals(courseId))).go();
      await (delete(localNotes)..where((t) => t.courseId.equals(courseId))).go();
      await (delete(
        localChatMessages,
      )..where((t) => t.courseId.equals(courseId))).go();
      await (delete(
        localFlashcards,
      )..where((t) => t.courseId.equals(courseId))).go();
      await (delete(
        localQuizQuestions,
      )..where((t) => t.courseId.equals(courseId))).go();
      await (delete(localCourses)..where((t) => t.id.equals(courseId))).go();
    });
  }

  // -------------------------------------------------------------------------
  // PDF belgeleri
  // -------------------------------------------------------------------------

  Stream<List<LocalDocument>> watchDocuments(String courseId) {
    return (select(localDocuments)
          ..where((t) => t.courseId.equals(courseId))
          ..orderBy([
            (t) => OrderingTerm(expression: t.createdAt, mode: OrderingMode.desc),
          ]))
        .watch();
  }

  Future<void> replaceDocuments(
    String courseId,
    List<LocalDocumentsCompanion> rows,
  ) async {
    await transaction(() async {
      await (delete(
        localDocuments,
      )..where((t) => t.courseId.equals(courseId))).go();
      if (rows.isNotEmpty) {
        await batch((batch) {
          batch.insertAllOnConflictUpdate(localDocuments, rows);
        });
      }
    });
  }

  Future<void> upsertDocument(LocalDocumentsCompanion row) =>
      into(localDocuments).insertOnConflictUpdate(row);

  Future<void> updateDocumentProgress({
    required String documentId,
    required String status,
    int? pageCount,
    int? chunkCount,
    int? ocrPages,
    String? errorMessage,
    bool clearError = false,
  }) async {
    await (update(
      localDocuments,
    )..where((t) => t.id.equals(documentId))).write(
      LocalDocumentsCompanion(
        status: Value(status),
        pageCount: pageCount == null ? const Value.absent() : Value(pageCount),
        chunkCount: chunkCount == null
            ? const Value.absent()
            : Value(chunkCount),
        ocrPages: ocrPages == null ? const Value.absent() : Value(ocrPages),
        errorMessage: clearError
            ? const Value(null)
            : errorMessage == null
            ? const Value.absent()
            : Value(errorMessage),
      ),
    );
  }

  Future<void> deleteDocumentLocal(String documentId) async {
    await (delete(localDocuments)..where((t) => t.id.equals(documentId))).go();
  }

  // -------------------------------------------------------------------------
  // Ders notları
  // -------------------------------------------------------------------------

  Stream<List<LocalNote>> watchNotes({String? courseId}) {
    final query = select(localNotes)
      ..orderBy([
        (t) => OrderingTerm(expression: t.createdAt, mode: OrderingMode.desc),
      ]);
    if (courseId != null) {
      query.where((t) => t.courseId.equals(courseId));
    }
    return query.watch();
  }

  Future<LocalNote?> noteById(String noteId) =>
      (select(localNotes)..where((t) => t.id.equals(noteId))).getSingleOrNull();

  Future<void> upsertNotes(List<LocalNotesCompanion> rows) async {
    if (rows.isEmpty) {
      return;
    }
    await batch((batch) {
      batch.insertAllOnConflictUpdate(localNotes, rows);
    });
  }

  Future<void> deleteNoteLocal(String noteId) async {
    await (delete(localNotes)..where((t) => t.id.equals(noteId))).go();
  }

  // -------------------------------------------------------------------------
  // Sohbet geçmişi
  // -------------------------------------------------------------------------

  Stream<List<LocalChatMessage>> watchChat(
    String courseId, {
    String? sessionId,
  }) {
    final query = select(localChatMessages)
      ..where((t) => t.courseId.equals(courseId))
      ..orderBy([
        (t) => OrderingTerm(expression: t.createdAt),
        (t) => OrderingTerm(expression: t.id),
      ]);
    if (sessionId != null) {
      query.where((t) => t.sessionId.equals(sessionId));
    }
    return query.watch();
  }

  Future<void> insertChatMessage(LocalChatMessagesCompanion row) =>
      into(localChatMessages).insertOnConflictUpdate(row);

  Future<void> replaceChatMessages(
    String courseId,
    List<LocalChatMessagesCompanion> rows,
  ) async {
    await transaction(() async {
      await (delete(
        localChatMessages,
      )..where((t) => t.courseId.equals(courseId))).go();
      if (rows.isNotEmpty) {
        await batch((batch) {
          batch.insertAllOnConflictUpdate(localChatMessages, rows);
        });
      }
    });
  }

  Future<void> deleteChatLocal(String courseId, {String? sessionId}) async {
    final query = delete(localChatMessages)
      ..where((t) => t.courseId.equals(courseId));
    if (sessionId != null) {
      query.where((t) => t.sessionId.equals(sessionId));
    }
    await query.go();
  }

  // -------------------------------------------------------------------------
  // Flashcard'lar
  // -------------------------------------------------------------------------

  Stream<List<LocalFlashcard>> watchFlashcards(String courseId) {
    return (select(localFlashcards)
          ..where((t) => t.courseId.equals(courseId))
          ..orderBy([(t) => OrderingTerm(expression: t.dueAt)]))
        .watch();
  }

  Future<List<LocalFlashcard>> dueFlashcards(
    String courseId, {
    DateTime? now,
    int limit = 200,
  }) {
    final moment = (now ?? DateTime.now()).toUtc();
    return (select(localFlashcards)
          ..where(
            (t) =>
                t.courseId.equals(courseId) &
                t.dueAt.isSmallerOrEqualValue(moment),
          )
          ..orderBy([(t) => OrderingTerm(expression: t.dueAt)])
          ..limit(limit))
        .get();
  }

  Future<void> replaceFlashcards(
    String courseId,
    List<LocalFlashcardsCompanion> rows,
  ) async {
    await transaction(() async {
      await (delete(
        localFlashcards,
      )..where((t) => t.courseId.equals(courseId))).go();
      if (rows.isNotEmpty) {
        await batch((batch) {
          batch.insertAllOnConflictUpdate(localFlashcards, rows);
        });
      }
    });
  }

  Future<void> upsertFlashcards(List<LocalFlashcardsCompanion> rows) async {
    if (rows.isEmpty) {
      return;
    }
    await batch((batch) {
      batch.insertAllOnConflictUpdate(localFlashcards, rows);
    });
  }

  /// Çevrimdışı SM-2: kartı yerelde günceller ve senkron kuyruğuna ekler.
  Future<LocalFlashcard> applyReview({
    required String cardId,
    required int quality,
    DateTime? now,
  }) {
    return transaction(() async {
      final card = await (select(
        localFlashcards,
      )..where((t) => t.id.equals(cardId))).getSingleOrNull();
      if (card == null) {
        throw StateError('Flashcard bulunamadı: $cardId');
      }
      final moment = now ?? DateTime.now();
      final result = Sm2.review(
        easeFactor: card.easeFactor,
        intervalDays: card.intervalDays,
        repetitions: card.repetitions,
        quality: quality,
        now: moment,
      );
      await (update(
        localFlashcards,
      )..where((t) => t.id.equals(cardId))).write(
        LocalFlashcardsCompanion(
          easeFactor: Value(result.easeFactor),
          intervalDays: Value(result.intervalDays),
          repetitions: Value(result.repetitions),
          dueAt: Value(result.dueAt),
        ),
      );
      await into(pendingReviews).insert(
        PendingReviewsCompanion.insert(
          flashcardId: cardId,
          quality: quality,
          reviewedAt: moment,
        ),
      );
      return card.copyWith(
        easeFactor: result.easeFactor,
        intervalDays: result.intervalDays,
        repetitions: result.repetitions,
        dueAt: result.dueAt,
      );
    });
  }

  /// Sunucudan dönen SM-2 durumunu yerel karta yazar (kuyruk senkronu).
  Future<void> updateCardSchedule({
    required String cardId,
    required double easeFactor,
    required int intervalDays,
    required int repetitions,
    required DateTime dueAt,
  }) async {
    await (update(
      localFlashcards,
    )..where((t) => t.id.equals(cardId))).write(
      LocalFlashcardsCompanion(
        easeFactor: Value(easeFactor),
        intervalDays: Value(intervalDays),
        repetitions: Value(repetitions),
        dueAt: Value(dueAt),
      ),
    );
  }

  Future<LocalFlashcard?> flashcardById(String cardId) =>
      (select(localFlashcards)..where((t) => t.id.equals(cardId)))
          .getSingleOrNull();

  // -------------------------------------------------------------------------
  // Quiz
  // -------------------------------------------------------------------------

  Stream<List<LocalQuizQuestion>> watchQuiz(String courseId) {
    return (select(localQuizQuestions)
          ..where((t) => t.courseId.equals(courseId))
          ..orderBy([
            (t) =>
                OrderingTerm(expression: t.createdAt, mode: OrderingMode.desc),
          ]))
        .watch();
  }

  Future<void> replaceQuizQuestions(
    String courseId,
    List<LocalQuizQuestionsCompanion> rows,
  ) async {
    await transaction(() async {
      await (delete(
        localQuizQuestions,
      )..where((t) => t.courseId.equals(courseId))).go();
      if (rows.isNotEmpty) {
        await batch((batch) {
          batch.insertAllOnConflictUpdate(localQuizQuestions, rows);
        });
      }
    });
  }

  Future<void> upsertQuizQuestions(
    List<LocalQuizQuestionsCompanion> rows,
  ) async {
    if (rows.isEmpty) {
      return;
    }
    await batch((batch) {
      batch.insertAllOnConflictUpdate(localQuizQuestions, rows);
    });
  }

  // -------------------------------------------------------------------------
  // Bekleyen tekrarlar (çevrimdışı kuyruk)
  // -------------------------------------------------------------------------

  Stream<int> watchPendingReviewCount() =>
      select(pendingReviews).watch().map((rows) => rows.length);

  Future<List<PendingReview>> pendingReviewRows() =>
      (select(
        pendingReviews,
      )..orderBy([(t) => OrderingTerm(expression: t.reviewedAt)])).get();

  Future<int> pendingReviewCount() async {
    final rows = await select(pendingReviews).get();
    return rows.length;
  }

  Future<void> deletePendingReview(int id) async {
    await (delete(pendingReviews)..where((t) => t.id.equals(id))).go();
  }

  Future<void> deletePendingForCard(String cardId) async {
    await (delete(
      pendingReviews,
    )..where((t) => t.flashcardId.equals(cardId))).go();
  }

  /// Sunucuda artık olmayan kartları (bekleyen tekrarı olanlar hariç) temizler.
  Future<void> pruneFlashcards(String courseId, Set<String> keepIds) async {
    final pendingCardIds = (await select(pendingReviews).get())
        .map((row) => row.flashcardId)
        .toSet();
    final local = await (select(
      localFlashcards,
    )..where((t) => t.courseId.equals(courseId))).get();
    final stale = local
        .where(
          (card) =>
              !keepIds.contains(card.id) && !pendingCardIds.contains(card.id),
        )
        .map((card) => card.id)
        .toList(growable: false);
    if (stale.isNotEmpty) {
      await (delete(localFlashcards)..where((t) => t.id.isIn(stale))).go();
    }
  }

  Future<void> deleteChatMessageLocal(String messageId) async {
    await (delete(
      localChatMessages,
    )..where((t) => t.id.equals(messageId))).go();
  }

  /// Drift `DateTime` değerlerini saniye veya milisaniye olarak saklayabilir;
  /// her iki biçimi de doğru okur.
  static DateTime _fromStoredDate(int raw) {
    final milliseconds = raw > 100000000000 ? raw : raw * 1000;
    return DateTime.fromMillisecondsSinceEpoch(
      milliseconds,
      isUtc: true,
    ).toLocal();
  }
}
