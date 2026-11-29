import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/models.dart';
import '../../providers/app_providers.dart';
import '../../providers/sync_controller.dart';
import '../chat/chat_screen.dart';
import '../common/widgets/offline_banner.dart';
import '../courses/courses_screen.dart';
import '../courses/widgets/server_settings_dialog.dart';
import '../documents/documents_screen.dart';
import '../notes/notes_screen.dart';
import '../study/study_screen.dart';

/// Responsive ana kabuk: geniş ekranda [NavigationRail], mobilde
/// [NavigationBar]; üstte çevrimdışı durum çubuğu.
class AppShell extends ConsumerStatefulWidget {
  const AppShell({super.key});

  @override
  ConsumerState<AppShell> createState() => _AppShellState();
}

class _AppShellState extends ConsumerState<AppShell> {
  static const _titles = [
    'Derslerim',
    'PDF Belgeleri',
    'Ders Notları',
    'Kaynak Atıflı Sohbet',
    'Çalışma Merkezi',
  ];

  static const _destinations = [
    (
      icon: Icons.school_outlined,
      selected: Icons.school_rounded,
      label: 'Dersler',
    ),
    (
      icon: Icons.picture_as_pdf_outlined,
      selected: Icons.picture_as_pdf_rounded,
      label: 'Belgeler',
    ),
    (
      icon: Icons.edit_note_outlined,
      selected: Icons.edit_note_rounded,
      label: 'Notlar',
    ),
    (icon: Icons.forum_outlined, selected: Icons.forum_rounded, label: 'Sohbet'),
    (
      icon: Icons.style_outlined,
      selected: Icons.style_rounded,
      label: 'Çalışma',
    ),
  ];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _refreshEverything());
  }

  Future<void> _refreshEverything() async {
    await _guard(() => ref.read(courseRepositoryProvider).refresh());
    final courseId = ref.read(selectedCourseIdProvider);
    if (courseId == null) {
      return;
    }
    await Future.wait([
      _guard(() => ref.read(documentRepositoryProvider).refresh(courseId)),
      _guard(() => ref.read(noteRepositoryProvider).refresh(courseId)),
      _guard(() => ref.read(chatRepositoryProvider).refresh(courseId)),
      _guard(() => ref.read(studyRepositoryProvider).refresh(courseId)),
    ]);
  }

  Future<void> _guard(Future<void> Function() action) async {
    try {
      await action();
    } on Object {
      // Çevrimdışı: yerel önbellek gösterilmeye devam eder.
    }
  }

  @override
  Widget build(BuildContext context) {
    final index = ref.watch(selectedTabProvider);
    final width = MediaQuery.sizeOf(context).width;
    final wide = width >= 900;
    final sync = ref.watch(syncControllerProvider);
    final theme = Theme.of(context);

    ref.listen<AsyncValue<List<Course>>>(coursesProvider, (previous, next) {
      final courses = next.valueOrNull;
      if (courses == null || courses.isEmpty) {
        return;
      }
      final current = ref.read(selectedCourseIdProvider);
      final exists =
          current != null && courses.any((course) => course.id == current);
      if (!exists) {
        Future<void>.microtask(() async {
          ref.read(selectedCourseIdProvider.notifier).state = courses.first.id;
          // İlk ders otomatik seçildiğinde belge/not/sohbet/çalışma cache'ini de doldur.
          await _refreshEverything();
        });
      }
    });

    ref.listen<bool>(syncControllerProvider.select((state) => state.online), (
      previous,
      next,
    ) {
      if (next && previous == false) {
        Future<void>.microtask(_refreshEverything);
      }
    });

    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(_titles[index]),
            if (index == 0)
              Text(
                'Offline-first ders notu ve çalışma asistanı',
                style: theme.textTheme.labelSmall,
              ),
          ],
        ),
        actions: [
          _SyncButton(sync: sync),
          IconButton(
            tooltip: 'Tema değiştir',
            onPressed: () => ref.read(settingsProvider.notifier).toggleTheme(),
            icon: Icon(
              theme.brightness == Brightness.dark
                  ? Icons.light_mode_outlined
                  : Icons.dark_mode_outlined,
            ),
          ),
          IconButton(
            tooltip: 'Sunucu ayarları',
            onPressed: () => showServerSettingsDialog(context),
            icon: const Icon(Icons.settings_outlined),
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: Row(
        children: [
          if (wide)
            NavigationRail(
              extended: width >= 1240,
              minExtendedWidth: 196,
              selectedIndex: index,
              onDestinationSelected: (value) =>
                  ref.read(selectedTabProvider.notifier).state = value,
              labelType: width >= 1240
                  ? NavigationRailLabelType.none
                  : NavigationRailLabelType.all,
              leading: const Padding(
                padding: EdgeInsets.fromLTRB(12, 12, 12, 20),
                child: Icon(Icons.auto_stories_rounded, size: 26),
              ),
              destinations: [
                for (final destination in _destinations)
                  NavigationRailDestination(
                    icon: Icon(destination.icon),
                    selectedIcon: Icon(destination.selected),
                    label: Text(destination.label),
                  ),
              ],
            ),
          const VerticalDivider(width: 1),
          Expanded(
            child: Column(
              children: [
                const OfflineBanner(),
                if (index > 0) const _CourseBar(),
                Expanded(
                  child: IndexedStack(
                    index: index,
                    children: const [
                      CoursesScreen(),
                      DocumentsScreen(),
                      NotesScreen(),
                      ChatScreen(),
                      StudyScreen(),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
      bottomNavigationBar: wide
          ? null
          : NavigationBar(
              selectedIndex: index,
              onDestinationSelected: (value) =>
                  ref.read(selectedTabProvider.notifier).state = value,
              destinations: [
                for (final destination in _destinations)
                  NavigationDestination(
                    icon: Icon(destination.icon),
                    selectedIcon: Icon(destination.selected),
                    label: destination.label,
                  ),
              ],
            ),
    );
  }
}

class _SyncButton extends ConsumerWidget {
  const _SyncButton({required this.sync});

  final SyncState sync;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    return IconButton(
      tooltip: sync.checking
          ? 'Sunucu kontrol ediliyor…'
          : sync.online
          ? 'Çevrimiçi'
          : 'Çevrimdışı — yerel önbellek kullanılıyor',
      onPressed: sync.checking
          ? null
          : () => ref.read(syncControllerProvider.notifier).refresh(),
      icon: sync.checking
          ? const SizedBox.square(
              dimension: 18,
              child: CircularProgressIndicator(strokeWidth: 2),
            )
          : Icon(
              sync.online
                  ? Icons.cloud_done_outlined
                  : Icons.cloud_off_outlined,
              color: sync.online
                  ? theme.colorScheme.primary
                  : theme.colorScheme.error,
            ),
    );
  }
}

/// Seçili ders çubuğu (Belgeler/Notlar/Sohbet/Çalışma sekmelerinde).
class _CourseBar extends ConsumerWidget {
  const _CourseBar();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final courses = ref.watch(coursesProvider).valueOrNull ?? const <Course>[];
    final selected = ref.watch(selectedCourseProvider);
    final theme = Theme.of(context);
    if (courses.isEmpty) {
      return const SizedBox.shrink();
    }
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(16, 6, 16, 6),
      decoration: BoxDecoration(
        border: Border(
          bottom: BorderSide(
            color: theme.colorScheme.outlineVariant.withValues(alpha: 0.5),
          ),
        ),
      ),
      child: Row(
        children: [
          Icon(
            Icons.menu_book_outlined,
            size: 18,
            color: theme.colorScheme.onSurfaceVariant,
          ),
          const SizedBox(width: 8),
          Text('Ders:', style: theme.textTheme.labelMedium),
          const SizedBox(width: 10),
          DropdownButtonHideUnderline(
            child: DropdownButton<String>(
              value: selected?.id,
              hint: const Text('Ders seçin'),
              borderRadius: BorderRadius.circular(12),
              items: [
                for (final course in courses)
                  DropdownMenuItem(value: course.id, child: Text(course.name)),
              ],
              onChanged: (value) {
                ref.read(selectedCourseIdProvider.notifier).state = value;
                if (value != null) {
                  Future<void>.microtask(() => _refreshCourse(ref, value));
                }
              },
            ),
          ),
          const Spacer(),
          if (selected != null)
            Text(
              '${selected.documentCount} belge · ${selected.noteCount} not',
              style: theme.textTheme.labelSmall,
            ),
        ],
      ),
    );
  }

  Future<void> _refreshCourse(WidgetRef ref, String courseId) async {
    final tasks = <Future<void> Function()>[
      () => ref.read(documentRepositoryProvider).refresh(courseId),
      () => ref.read(noteRepositoryProvider).refresh(courseId),
      () => ref.read(chatRepositoryProvider).refresh(courseId),
      () => ref.read(studyRepositoryProvider).refresh(courseId),
    ];
    for (final task in tasks) {
      try {
        await task();
      } on Object {
        // Çevrimdışıysa yerel veri korunur.
      }
    }
  }
}
