import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../core/config/app_config.dart';
import '../data/local/app_database.dart';
import '../data/models.dart';
import '../data/remote/api_client.dart';
import '../data/repositories/chat_repository.dart';
import '../data/repositories/course_repository.dart';
import '../data/repositories/document_repository.dart';
import '../data/repositories/feynman_repository.dart';
import '../data/repositories/note_repository.dart';
import '../data/repositories/study_repository.dart';

/// `main()` içinde gerçek `SharedPreferences` ile override edilir.
final sharedPreferencesProvider = Provider<SharedPreferences>(
  (ref) =>
      throw UnimplementedError('sharedPreferencesProvider override edilmeli.'),
);

/// Yerel SQLite; testlerde `AppDatabase(NativeDatabase.memory())` verilir.
final databaseProvider = Provider<AppDatabase>((ref) {
  final database = AppDatabase();
  ref.onDispose(database.close);
  return database;
});

/// Sunucu adresi + tema tercihi (kalıcı).
class AppSettings {
  const AppSettings({required this.serverUrl, required this.themeMode});

  final String serverUrl;
  final ThemeMode themeMode;

  AppSettings copyWith({String? serverUrl, ThemeMode? themeMode}) =>
      AppSettings(
        serverUrl: serverUrl ?? this.serverUrl,
        themeMode: themeMode ?? this.themeMode,
      );
}

class SettingsController extends Notifier<AppSettings> {
  @override
  AppSettings build() {
    final prefs = ref.watch(sharedPreferencesProvider);
    final storedUrl = prefs.getString(AppConfig.serverUrlKey);
    return AppSettings(
      serverUrl: AppConfig.normalize(storedUrl ?? AppConfig.defaultBaseUrl),
      themeMode: AppConfig.themeModeFromName(
        prefs.getString(AppConfig.themeModeKey),
      ),
    );
  }

  Future<void> setServerUrl(String raw) async {
    final normalized = AppConfig.normalize(raw);
    await ref
        .read(sharedPreferencesProvider)
        .setString(AppConfig.serverUrlKey, normalized);
    state = state.copyWith(serverUrl: normalized);
  }

  Future<void> resetServerUrl() async {
    final prefs = ref.read(sharedPreferencesProvider);
    await prefs.remove(AppConfig.serverUrlKey);
    state = state.copyWith(serverUrl: AppConfig.defaultBaseUrl);
  }

  Future<void> setThemeMode(ThemeMode mode) async {
    await ref
        .read(sharedPreferencesProvider)
        .setString(AppConfig.themeModeKey, AppConfig.themeModeName(mode));
    state = state.copyWith(themeMode: mode);
  }

  Future<void> toggleTheme() async {
    final isDark =
        state.themeMode == ThemeMode.dark ||
        (state.themeMode == ThemeMode.system &&
            WidgetsBinding.instance.platformDispatcher.platformBrightness ==
                Brightness.dark);
    await setThemeMode(isDark ? ThemeMode.light : ThemeMode.dark);
  }
}

final settingsProvider = NotifierProvider<SettingsController, AppSettings>(
  SettingsController.new,
);

final themeModeProvider = Provider<ThemeMode>(
  (ref) => ref.watch(settingsProvider.select((settings) => settings.themeMode)),
);

final apiClientProvider = Provider<ApiClient>((ref) {
  final baseUrl = ref.watch(
    settingsProvider.select((settings) => settings.serverUrl),
  );
  final client = ApiClient(baseUrl: baseUrl);
  ref.onDispose(client.close);
  return client;
});

final courseRepositoryProvider = Provider<CourseRepository>(
  (ref) => CourseRepository(
    db: ref.watch(databaseProvider),
    api: ref.watch(apiClientProvider),
  ),
);

final documentRepositoryProvider = Provider<DocumentRepository>(
  (ref) => DocumentRepository(
    db: ref.watch(databaseProvider),
    api: ref.watch(apiClientProvider),
  ),
);

final noteRepositoryProvider = Provider<NoteRepository>(
  (ref) => NoteRepository(
    db: ref.watch(databaseProvider),
    api: ref.watch(apiClientProvider),
  ),
);

final chatRepositoryProvider = Provider<ChatRepository>(
  (ref) => ChatRepository(
    db: ref.watch(databaseProvider),
    api: ref.watch(apiClientProvider),
  ),
);

final studyRepositoryProvider = Provider<StudyRepository>(
  (ref) => StudyRepository(
    db: ref.watch(databaseProvider),
    api: ref.watch(apiClientProvider),
  ),
);

/// Feynman değerlendirmesi + cihaz içi geçmiş önbelleği.
final feynmanRepositoryProvider = Provider<FeynmanRepository>(
  (ref) => FeynmanRepository(
    db: ref.watch(databaseProvider),
    api: ref.watch(apiClientProvider),
  ),
);

// ---------------------------------------------------------------------------
// Seçili ders
// ---------------------------------------------------------------------------

/// Alt navigasyon sekmesi (0: Dersler, 1: Belgeler, 2: Notlar, 3: Sohbet,
/// 4: Çalışma). Ekranlar birbirini yönlendirebilsin diye global tutulur.
final selectedTabProvider = StateProvider<int>((ref) => 0);

final selectedCourseIdProvider = StateProvider<String?>((ref) => null);

final selectedCourseProvider = Provider<Course?>((ref) {
  final selectedId = ref.watch(selectedCourseIdProvider);
  final courses = ref.watch(coursesProvider).valueOrNull ?? const <Course>[];
  if (selectedId == null) {
    return null;
  }
  for (final course in courses) {
    if (course.id == selectedId) {
      return course;
    }
  }
  return null;
});

// ---------------------------------------------------------------------------
// Yerel-önce akışlar
// ---------------------------------------------------------------------------

final coursesProvider = StreamProvider<List<Course>>(
  (ref) => ref.watch(courseRepositoryProvider).watchCourses(),
);

final documentsProvider = StreamProvider.autoDispose
    .family<List<PdfDocument>, String>(
      (ref, courseId) =>
          ref.watch(documentRepositoryProvider).watchDocuments(courseId),
    );

final documentProgressProvider = StreamProvider.autoDispose
    .family<DocumentProgress, String>(
      (ref, documentId) =>
          ref.watch(documentRepositoryProvider).monitor(documentId),
    );

// `autoDispose`: ders değiştikçe eski `drift` abonelikleri bellekte birikmez.
final notesProvider = StreamProvider.autoDispose.family<List<Note>, String>(
  (ref, courseId) => ref.watch(noteRepositoryProvider).watchNotes(courseId),
);

final chatHistoryProvider = StreamProvider.autoDispose
    .family<List<ChatTurn>, String>(
      (ref, courseId) =>
          ref.watch(chatRepositoryProvider).watchHistory(courseId),
    );

final flashcardsProvider = StreamProvider.autoDispose
    .family<List<Flashcard>, String>(
      (ref, courseId) =>
          ref.watch(studyRepositoryProvider).watchCards(courseId),
    );

final quizProvider = StreamProvider.autoDispose
    .family<List<QuizQuestion>, String>(
      (ref, courseId) => ref.watch(studyRepositoryProvider).watchQuiz(courseId),
    );

final pendingReviewsProvider = StreamProvider<int>(
  (ref) => ref.watch(studyRepositoryProvider).watchPendingCount(),
);

/// Feynman değerlendirme geçmişi (yerel önbellek → çevrimdışı okunur).
final feynmanHistoryProvider = StreamProvider.autoDispose
    .family<List<FeynmanEvaluation>, String>(
      (ref, courseId) =>
          ref.watch(feynmanRepositoryProvider).watchHistory(courseId),
    );

/// Sistem sağlığı (Ollama, bge-m3, ChromaDB, OCR).
final healthProvider = FutureProvider<HealthStatus>(
  (ref) => ref.watch(apiClientProvider).health(),
);

/// Hibrit LLM ayarları (`GET /api/settings/llm`); diyalog açılınca tazelenir.
final llmSettingsProvider = FutureProvider<LlmSettings>(
  (ref) => ref.watch(apiClientProvider).getLlmSettings(),
);
