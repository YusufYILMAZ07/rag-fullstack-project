import 'dart:convert';

import 'package:drift/drift.dart';

import '../../core/network/api_exception.dart';
import '../local/app_database.dart';
import '../models.dart';
import '../remote/api_client.dart';

/// Flashcard (SM-2) + quiz: üretim sunucuda, çözüm tamamen çevrimdışı.
class StudyRepository {
  StudyRepository({required AppDatabase db, required ApiClient api})
    : _db = db,
      _api = api;

  final AppDatabase _db;
  final ApiClient _api;

  Stream<List<Flashcard>> watchCards(String courseId) => _db
      .watchFlashcards(courseId)
      .map((rows) => rows.map(_toCard).toList(growable: false));

  Stream<List<QuizQuestion>> watchQuiz(String courseId) => _db
      .watchQuiz(courseId)
      .map((rows) => rows.map(_toQuestion).toList(growable: false));

  Future<List<Flashcard>> dueCards(String courseId, {DateTime? now}) async {
    final rows = await _db.dueFlashcards(courseId, now: now);
    return rows.map(_toCard).toList(growable: false);
  }

  /// Kartları ve quiz sorularını sunucudan çeker (yerel kopyayı korur).
  ///
  /// 1. Önce bekleyen SM-2 puanları gönderilir; böylece sunucudaki güncel
  ///    durum ile yerel kuyruk çakışmaz.
  /// 2. Kuyrukta hâlâ bekleyen kartların yerel SM-2 alanları **ezilmez**;
  ///    bunlar bir sonraki senkronda sunucuya aktarılır.
  /// 3. Quiz soruları silinip yeniden yazılmaz; sayfa sayfa çekilip
  ///    `upsertQuizQuestions` ile birleştirilir (eski sorular korunur).
  Future<void> refresh(String courseId) async {
    await syncPending();
    final pendingCardIds = await _db.pendingFlashcardIds();
    final cards = await _api.courseFlashcards(courseId);
    final questions = await _fetchAllQuiz(courseId);

    await _db.upsertFlashcards([
      for (final card in cards)
        if (!pendingCardIds.contains(card.id)) _cardCompanion(card),
    ]);
    await _db.pruneFlashcards(courseId, {for (final card in cards) card.id});
    await _db.upsertQuizQuestions([
      for (final question in questions) _questionCompanion(question),
    ]);
  }

  /// Quiz uç noktasını `limit` üst sınırına (200) sayfalayarak tüm soruları çeker.
  Future<List<QuizQuestion>> _fetchAllQuiz(String courseId) async {
    const pageSize = 200;
    final questions = <QuizQuestion>[];
    var offset = 0;
    while (offset <= 10000) {
      final page = await _api.courseQuiz(
        courseId,
        limit: pageSize,
        offset: offset,
      );
      questions.addAll(page);
      if (page.length < pageSize) {
        break;
      }
      offset += pageSize;
    }
    return questions;
  }

  Future<StudySet> generate({
    required String courseId,
    String? noteId,
    int cardCount = 10,
    int questionCount = 5,
  }) async {
    final set = await _api.generateStudySet(
      courseId: courseId,
      noteId: noteId,
      cardCount: cardCount,
      questionCount: questionCount,
    );
    await _db.upsertFlashcards([
      for (final card in set.flashcards) _cardCompanion(card),
    ]);
    await _db.upsertQuizQuestions([
      for (final question in set.quiz) _questionCompanion(question),
    ]);
    return set;
  }

  /// Puanı önce yerelde uygular (anında çalışır), sonra sunucuya yollar.
  ///
  /// Sunucu erişilemezse puan `PendingReviews` kuyruğunda kalır ve bağlantı
  /// geri geldiğinde [syncPending] ile gönderilir. Sunucu başarılı olursa
  /// **yalnızca bu çağrının** kuyruk satırı silinir; aynı kart için bekleyen
  /// eski puanlar korunur.
  Future<Flashcard> review(String cardId, int quality) async {
    final applied = await _db.applyReview(cardId: cardId, quality: quality);
    try {
      final result = await _api.reviewFlashcard(cardId, quality: quality);
      await _db.updateCardSchedule(
        cardId: cardId,
        easeFactor: result.easeFactor,
        intervalDays: result.intervalDays,
        repetitions: result.repetitions,
        dueAt: result.dueAt,
      );
      await _db.deletePendingById(applied.pendingId);
    } on ApiException catch (error) {
      if (error.isNotFound) {
        // Kart sunucuda silinmiş: bu puanı kuyrukta tutmanın anlamı yok.
        await _db.deletePendingById(applied.pendingId);
      } else {
        await _db.incrementPendingAttempt(applied.pendingId, error.message);
      }
      // Ağ hatası: kuyrukta kalır, SyncController daha sonra dener.
    }
    final row = await _db.flashcardById(cardId);
    if (row == null) {
      throw StateError('Kart yerelde bulunamadı: $cardId');
    }
    return _toCard(row);
  }

  /// Aynı anda birden çok senkronun kuyruğu mükerrer göndermesini engeller.
  Future<int>? _syncFuture;

  /// Bekleyen tüm tekrarları sırayla sunucuya gönderir; başarılanları siler.
  ///
  /// Eşzamanlı çağrılar aynı future'ı paylaşır (`_syncFuture` kilidi). 404
  /// (kart silinmiş) veya 5 başarısız denemeden sonra satır düşürülür; ağ
  /// hatalarında döngü kırılır ve satır bir sonraki denemeye bırakılır.
  Future<int> syncPending() {
    final existing = _syncFuture;
    if (existing != null) {
      return existing;
    }
    final future = _drainPending();
    _syncFuture = future;
    return future.whenComplete(() {
      if (identical(_syncFuture, future)) {
        _syncFuture = null;
      }
    });
  }

  static const int _maxSyncAttempts = 5;

  Future<int> _drainPending() async {
    final pending = await _db.pendingReviewRows();
    var synced = 0;
    for (final item in pending) {
      if (item.attempts >= _maxSyncAttempts) {
        await _db.deletePendingById(item.id);
        continue;
      }
      try {
        final result = await _api.reviewFlashcard(
          item.flashcardId,
          quality: item.quality,
        );
        await _db.updateCardSchedule(
          cardId: item.flashcardId,
          easeFactor: result.easeFactor,
          intervalDays: result.intervalDays,
          repetitions: result.repetitions,
          dueAt: result.dueAt,
        );
        await _db.deletePendingById(item.id);
        synced += 1;
      } on ApiException catch (error) {
        if (error.isNotFound) {
          // Kart sunucuda yok (silinmiş): kuyruktan düşür.
          await _db.deletePendingById(item.id);
          continue;
        }
        final attempts = await _db.incrementPendingAttempt(
          item.id,
          error.message,
        );
        if (attempts >= _maxSyncAttempts) {
          await _db.deletePendingById(item.id);
          continue;
        }
        // Sunucu hâlâ erişilemiyor; kalanları hemen denemeyip döngüyü kır.
        break;
      }
    }
    return synced;
  }

  Future<int> pendingCount() => _db.pendingReviewCount();

  Stream<int> watchPendingCount() => _db.watchPendingReviewCount();

  Flashcard _toCard(LocalFlashcard row) => Flashcard(
    id: row.id,
    courseId: row.courseId,
    front: row.front,
    back: row.back,
    sourceRef: row.sourceRef,
    easeFactor: row.easeFactor,
    intervalDays: row.intervalDays,
    repetitions: row.repetitions,
    dueAt: row.dueAt,
  );

  LocalFlashcardsCompanion _cardCompanion(Flashcard card) =>
      LocalFlashcardsCompanion.insert(
        id: card.id,
        courseId: card.courseId,
        front: card.front,
        back: card.back,
        sourceRef: Value(card.sourceRef),
        repetitions: Value(card.repetitions),
        intervalDays: Value(card.intervalDays),
        easeFactor: Value(card.easeFactor),
        dueAt: card.dueAt,
      );

  QuizQuestion _toQuestion(LocalQuizQuestion row) => QuizQuestion(
    id: row.id,
    courseId: row.courseId,
    question: row.question,
    options: _decodeOptions(row.optionsJson),
    correctIndex: row.correctIndex,
    explanation: row.explanation,
    sourceRef: row.sourceRef,
  );

  LocalQuizQuestionsCompanion _questionCompanion(QuizQuestion question) =>
      LocalQuizQuestionsCompanion.insert(
        id: question.id,
        courseId: question.courseId,
        question: question.question,
        optionsJson: jsonEncode(question.options),
        correctIndex: Value(question.correctIndex),
        explanation: Value(question.explanation),
        sourceRef: Value(question.sourceRef),
        createdAt: DateTime.now(),
      );

  static List<String> _decodeOptions(String raw) {
    if (raw.isEmpty) {
      return const [];
    }
    try {
      final decoded = jsonDecode(raw);
      if (decoded is List) {
        return decoded.map((item) => item.toString()).toList(growable: false);
      }
    } on FormatException {
      return const [];
    }
    return const [];
  }
}
