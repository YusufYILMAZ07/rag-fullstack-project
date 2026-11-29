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
  Future<void> refresh(String courseId) async {
    final cards = await _api.courseFlashcards(courseId);
    final questions = await _api.courseQuiz(courseId, limit: 50);
    await _db.upsertFlashcards([
      for (final card in cards) _cardCompanion(card),
    ]);
    await _db.pruneFlashcards(courseId, {for (final card in cards) card.id});
    await _db.replaceQuizQuestions(courseId, [
      for (final question in questions) _questionCompanion(question),
    ]);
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
  /// geri geldiğinde [syncPending] ile gönderilir.
  Future<Flashcard> review(String cardId, int quality) async {
    await _db.applyReview(cardId: cardId, quality: quality);
    try {
      final result = await _api.reviewFlashcard(cardId, quality: quality);
      await _db.updateCardSchedule(
        cardId: cardId,
        easeFactor: result.easeFactor,
        intervalDays: result.intervalDays,
        repetitions: result.repetitions,
        dueAt: result.dueAt,
      );
      await _db.deletePendingForCard(cardId);
    } on ApiException catch (error) {
      if (error.isNotFound) {
        await _db.deletePendingForCard(cardId);
      }
      // Ağ hatası: kuyrukta kalır, SyncController daha sonra dener.
    }
    final row = await _db.flashcardById(cardId);
    if (row == null) {
      throw StateError('Kart yerelde bulunamadı: $cardId');
    }
    return _toCard(row);
  }

  /// Bekleyen tüm tekrarları sırayla sunucuya gönderir; başarılanları siler.
  Future<int> syncPending() async {
    final pending = await _db.pendingReviewRows();
    var synced = 0;
    for (final item in pending) {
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
        await _db.deletePendingReview(item.id);
        synced += 1;
      } on ApiException catch (error) {
        if (error.isNotFound) {
          // Kart sunucuda yok (silinmiş): kuyruktan düşür.
          await _db.deletePendingReview(item.id);
          continue;
        }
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
