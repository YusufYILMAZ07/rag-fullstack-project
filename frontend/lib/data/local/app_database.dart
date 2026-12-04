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

/// Feynman değerlendirme geçmişi: sunucunun ürettiği sonuç cihazda saklanır,
/// böylece geçmiş çevrimdışıyken de okunur.
@DataClassName('LocalFeynmanSession')
class LocalFeynmanSessions extends Table {
  TextColumn get id => text()();
  TextColumn get courseId => text()();
  TextColumn get topic => text()();
  TextColumn get explanation => text()();
  IntColumn get score => integer().withDefault(const Constant(0))();
  TextColumn get mastery => text().withDefault(const Constant('beginner'))();
  TextColumn get feedback => text().withDefault(const Constant(''))();

  /// JSON dizileri: `["madde", ...]`, `[{misconception, correction, severity}]`,
  /// `[{doc_id, file_name, page_number, ...}]`.
  TextColumn get missingPointsJson => text().withDefault(const Constant('[]'))();
  TextColumn get misconceptionsJson => text().withDefault(
    const Constant('[]'),
  )();
  TextColumn get followUpQuestion => text().withDefault(const Constant(''))();
  TextColumn get citationsJson => text().withDefault(const Constant('[]'))();
  IntColumn get retrievedChunks => integer().withDefault(const Constant(0))();
  TextColumn get model => text().withDefault(const Constant(''))();
  TextColumn get engine => text().withDefault(const Constant(''))();
  TextColumn get provider => text().withDefault(const Constant(''))();
  BoolColumn get fallbackUsed => boolean().withDefault(const Constant(false))();
  TextColumn get fallbackReason => text().withDefault(const Constant(''))();
  IntColumn get latencyMs => integer().withDefault(const Constant(0))();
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

  /// Kaç kez gönderilmeye çalışıldığı (sonsuz yeniden denemeyi kesmek için).
  IntColumn get attempts => integer().withDefault(const Constant(0))();

  /// Son gönderim hatası (jüri/demo sırasında tanılama için).
  TextColumn get lastError => text().nullable()();
}

@DriftDatabase(
  tables: [
    LocalCourses,
    LocalDocuments,
    LocalNotes,
    LocalChatMessages,
    LocalFlashcards,
    LocalQuizQuestions,
    LocalFeynmanSessions,
    PendingReviews,
  ],
)
class AppDatabase extends _$AppDatabase {
  /// Testlerde `NativeDatabase.memory()` verilebilir; üretimde dosya tabanlı
  /// SQLite (drift_flutter) kullanılır.
  AppDatabase([QueryExecutor? executor])
    : super(executor ?? driftDatabase(name: 'offline_notes'));

  @override
  int get schemaVersion => 3;

  @override
  MigrationStrategy get migration => MigrationStrategy(
    onCreate: (Migrator m) async => m.createAll(),
    onUpgrade: (Migrator m, int from, int to) async {
      if (from < 2) {
        await m.addColumn(pendingReviews, pendingReviews.attempts);
        await m.addColumn(pendingReviews, pendingReviews.lastError);
      }
      if (from < 3) {
        // Feynman geçmişi yeni tablo: mevcut ders/kart verisi korunur.
        await m.createTable(localFeynmanSessions);
      }
    },
  );

  // -------------------------------------------------------------------------
  // Dersler
  // -------------------------------------------------------------------------

  /// Dersleri yerel belge/not/kart sayılarıyla birlikte canlı yayınlar.
  ///
  /// `due_count` SQLite içinde `strftime('%s','now')` ile **her sorguda**
  /// hesaplanır; sabit bir `nowSeconds` değişkeni kullanılsaydı uygulama açık
  /// kaldıkça tekrar sayısı donar ve kartlar zamanı geldiği hâlde görünmezdi.
  Stream<List<Course>> watchCourseSummaries() {
    return customSelect(
      '''
      SELECT c.id AS id, c.name AS name, c.description AS description,
             c.created_at AS created_at, c.updated_at AS updated_at,
             (SELECT COUNT(*) FROM local_documents d
                WHERE d.course_id = c.id) AS document_count,
             (SELECT COUNT(*) FROM local_notes n
                WHERE n.course_id = c.id) AS note_count,
             (SELECT COUNT(*) FROM local_flashcards f
                WHERE f.course_id = c.id
                  AND f.due_at <= CAST(strftime('%s', 'now') AS INTEGER)) AS due_count
      FROM local_courses c
      ORDER BY c.name COLLATE NOCASE ASC
      ''',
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
      await (delete(
        localFeynmanSessions,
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
  ///
  /// Döndürülen kayıt, **yalnızca bu çağrıda** oluşturulan kuyruk satırının
  /// `pendingId` değerini taşır. Sunucu çağrısı başarılı olduğunda kartın tüm
  /// bekleyen satırları değil, sadece bu satır silinir; böylece aynı kart için
  /// daha önce kuyruğa girmiş puanlar kaybolmaz.
  Future<({LocalFlashcard card, int pendingId})> applyReview({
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
      final pendingId = await into(pendingReviews).insert(
        PendingReviewsCompanion.insert(
          flashcardId: cardId,
          quality: quality,
          reviewedAt: moment,
        ),
      );
      return (
        card: card.copyWith(
          easeFactor: result.easeFactor,
          intervalDays: result.intervalDays,
          repetitions: result.repetitions,
          dueAt: result.dueAt,
        ),
        pendingId: pendingId,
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
  // Feynman değerlendirmeleri
  // -------------------------------------------------------------------------

  /// Dersin değerlendirme geçmişi (yeniden eskiye).
  Stream<List<LocalFeynmanSession>> watchFeynmanSessions(String courseId) {
    return (select(localFeynmanSessions)
          ..where((t) => t.courseId.equals(courseId))
          ..orderBy([
            (t) =>
                OrderingTerm(expression: t.createdAt, mode: OrderingMode.desc),
            (t) => OrderingTerm(expression: t.id, mode: OrderingMode.desc),
          ]))
        .watch();
  }

  Future<void> upsertFeynmanSessions(
    List<LocalFeynmanSessionsCompanion> rows,
  ) async {
    if (rows.isEmpty) {
      return;
    }
    await batch((batch) {
      batch.insertAllOnConflictUpdate(localFeynmanSessions, rows);
    });
  }

  /// Sunucuda artık bulunmayan kayıtları düşürür (başka cihazda silinenler).
  Future<void> pruneFeynmanSessions(
    String courseId,
    Set<String> keepIds,
  ) async {
    final local = await (select(
      localFeynmanSessions,
    )..where((t) => t.courseId.equals(courseId))).get();
    final stale = local
        .where((row) => !keepIds.contains(row.id))
        .map((row) => row.id)
        .toList(growable: false);
    if (stale.isNotEmpty) {
      await (delete(
        localFeynmanSessions,
      )..where((t) => t.id.isIn(stale))).go();
    }
  }

  Future<void> deleteFeynmanSessionLocal(String sessionId) async {
    await (delete(
      localFeynmanSessions,
    )..where((t) => t.id.equals(sessionId))).go();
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

  /// Kuyrukta bekleyen kart kimlikleri (refresh'in yerel SM-2 durumunu
  /// ezmemesi için).
  Future<Set<String>> pendingFlashcardIds() async {
    final rows = await select(pendingReviews).get();
    return rows.map((row) => row.flashcardId).toSet();
  }

  /// Yalnızca verilen kuyruk satırını siler (aynı kartın diğer puanları kalır).
  Future<void> deletePendingById(int id) async {
    await (delete(pendingReviews)..where((t) => t.id.equals(id))).go();
  }

  /// Başarısız gönderim sayacını artırır ve son hatayı kaydeder.
  ///
  /// Döndürülen değer güncel `attempts` sayısıdır; çağıran taraf üst sınırı
  /// aşınca satırı düşürür.
  Future<int> incrementPendingAttempt(int id, String error) async {
    final row = await (select(
      pendingReviews,
    )..where((t) => t.id.equals(id))).getSingleOrNull();
    if (row == null) {
      return 0;
    }
    final attempts = row.attempts + 1;
    await (update(
      pendingReviews,
    )..where((t) => t.id.equals(id))).write(
      PendingReviewsCompanion(
        attempts: Value(attempts),
        lastError: Value(error),
      ),
    );
    return attempts;
  }

  /// Sunucuda artık olmayan kartları (bekleyen tekrarı olanlar hariç) temizler.
  Future<void> pruneFlashcards(String courseId, Set<String> keepIds) async {
    final pendingCardIds = await pendingFlashcardIds();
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
