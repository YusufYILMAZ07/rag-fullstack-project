import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_exception.dart';
import '../../data/models.dart';
import '../../providers/app_providers.dart';
import '../common/widgets/empty_state.dart';
import '../common/widgets/error_card.dart';
import 'widgets/course_card.dart';
import 'widgets/course_form_dialog.dart';
import 'widgets/health_summary_card.dart';
import 'widgets/server_settings_dialog.dart';

/// Derslerim: sistem sağlığı, tema/sunucu ayarları ve ders yönetimi.
class CoursesScreen extends ConsumerWidget {
  const CoursesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final coursesAsync = ref.watch(coursesProvider);
    final courses = coursesAsync.valueOrNull ?? const <Course>[];
    final theme = Theme.of(context);

    return RefreshIndicator(
      onRefresh: () => _refresh(context, ref),
      child: CustomScrollView(
        physics: const AlwaysScrollableScrollPhysics(),
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(20, 20, 20, 12),
            sliver: SliverToBoxAdapter(
              child: Wrap(
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 16,
                runSpacing: 14,
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Kütüphanen', style: theme.textTheme.headlineMedium),
                      const SizedBox(height: 4),
                      Text(
                        '${courses.length} ders · PDF yükle, not üret, çalış.',
                        style: theme.textTheme.bodySmall,
                      ),
                    ],
                  ),
                  Wrap(
                    spacing: 10,
                    children: [
                      OutlinedButton.icon(
                        onPressed: () => showServerSettingsDialog(context),
                        icon: const Icon(Icons.settings_outlined, size: 18),
                        label: const Text('Sunucu'),
                      ),
                      FilledButton.icon(
                        onPressed: () => _create(context),
                        icon: const Icon(Icons.add_rounded, size: 18),
                        label: const Text('Yeni Ders'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
          const SliverPadding(
            padding: EdgeInsets.fromLTRB(20, 0, 20, 16),
            sliver: SliverToBoxAdapter(child: HealthSummaryCard()),
          ),
          if (coursesAsync.hasError)
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
              sliver: SliverToBoxAdapter(
                child: ErrorCard(
                  title: 'Dersler yüklenemedi',
                  message:
                      '${asyncErrorText(coursesAsync.error)} Yerel önbellek '
                      'boş görünüyor; bağlantı gelince yeniden deneyin.',
                  onRetry: () => _retry(context, ref),
                  secondaryAction: OutlinedButton.icon(
                    onPressed: () => _create(context),
                    icon: const Icon(Icons.add_rounded, size: 18),
                    label: const Text('Yeni Ders'),
                  ),
                ),
              ),
            )
          else if (coursesAsync.isLoading && courses.isEmpty)
            const SliverFillRemaining(
              hasScrollBody: false,
              child: Center(child: CircularProgressIndicator()),
            )
          else if (courses.isEmpty)
            SliverToBoxAdapter(
              child: SizedBox(
                height: 340,
                child: EmptyState(
                  icon: Icons.library_books_outlined,
                  title: 'Henüz ders yok',
                  message:
                      'İlk dersini oluştur, PDF yükle ve yapay zekâ destekli '
                      'notlarla çalışmaya başla.',
                  action: FilledButton.icon(
                    onPressed: () => _create(context),
                    icon: const Icon(Icons.add_rounded, size: 18),
                    label: const Text('Ders oluştur'),
                  ),
                ),
              ),
            )
          else
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
              sliver: SliverGrid(
                gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(
                  maxCrossAxisExtent: 400,
                  mainAxisExtent: 212,
                  crossAxisSpacing: 16,
                  mainAxisSpacing: 16,
                ),
                delegate: SliverChildBuilderDelegate(
                  (context, index) => CourseCard(course: courses[index]),
                  childCount: courses.length,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Future<void> _refresh(BuildContext context, WidgetRef ref) async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(courseRepositoryProvider).refresh();
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Dersler yenilenemedi: ${error.message}')),
      );
    }
  }

  /// Hata kartının birincil aksiyonu: sağlayıcıyı tazeleyip yeniden dener.
  Future<void> _retry(BuildContext context, WidgetRef ref) async {
    final messenger = ScaffoldMessenger.of(context);
    ref.invalidate(coursesProvider);
    try {
      await ref.read(courseRepositoryProvider).refresh();
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Dersler hâlâ yüklenemiyor: ${error.message}')),
      );
    }
  }

  Future<void> _create(BuildContext context) async {
    await showCourseFormDialog(context);
  }
}
