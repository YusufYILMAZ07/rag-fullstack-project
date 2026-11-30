import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_exception.dart';
import '../../core/utils/formatting.dart';
import '../../data/models.dart';
import '../../providers/app_providers.dart';
import '../../providers/sync_controller.dart';
import '../common/widgets/confirm_dialog.dart';
import '../common/widgets/empty_state.dart';
import '../common/widgets/error_card.dart';
import 'note_detail_page.dart';
import 'widgets/note_generator_dialog.dart';

/// Map-Reduce ders notları: üretim, offline okuma, dışa aktarma ve silme.
class NotesScreen extends ConsumerWidget {
  const NotesScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final course = ref.watch(selectedCourseProvider);
    if (course == null) {
      return EmptyState(
        icon: Icons.edit_note_outlined,
        title: 'Önce bir ders seçin',
        message: 'Not üretmek ve okumak için bir ders seçin.',
        action: FilledButton.icon(
          onPressed: () => ref.read(selectedTabProvider.notifier).state = 0,
          icon: const Icon(Icons.school_outlined, size: 18),
          label: const Text('Derslerime git'),
        ),
      );
    }

    final notesAsync = ref.watch(notesProvider(course.id));
    final notes = notesAsync.valueOrNull ?? const <Note>[];
    final theme = Theme.of(context);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 10),
          child: Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 12,
            runSpacing: 10,
            children: [
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('Ders Notları', style: theme.textTheme.headlineSmall),
                  const SizedBox(height: 2),
                  Text(
                    '${notes.length} not · Cornell, özet ve detaylı formatlar',
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
              Wrap(
                spacing: 10,
                children: [
                  IconButton(
                    tooltip: 'Notları yenile',
                    onPressed: () => _refresh(context, ref, course.id),
                    icon: const Icon(Icons.refresh_rounded),
                  ),
                  FilledButton.icon(
                    onPressed: () => _generate(context, ref, course.id),
                    icon: const Icon(Icons.auto_awesome, size: 18),
                    label: const Text('Not Üret'),
                  ),
                ],
              ),
            ],
          ),
        ),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Önbellekte veri varsa tam ekran hata yerine listenin üstünde
              // yalnızca kompakt bir hata şeridi gösterilir.
              if (notesAsync.hasError && notes.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 4, 20, 10),
                  child: ErrorCard(
                    compact: true,
                    title: 'Notlar güncellenemedi',
                    message:
                        'Yerel önbellekteki ${notes.length} not gösteriliyor. '
                        '${asyncErrorText(notesAsync.error)}',
                    onRetry: () => _refresh(context, ref, course.id),
                  ),
                ),
              Expanded(
                child: RefreshIndicator(
                  onRefresh: () => _refresh(context, ref, course.id),
                  child: notes.isEmpty
                      ? ListView(
                          physics: const AlwaysScrollableScrollPhysics(),
                          padding: notesAsync.hasError
                              ? const EdgeInsets.fromLTRB(20, 4, 20, 24)
                              : EdgeInsets.zero,
                          children: [
                            if (notesAsync.hasError)
                              ErrorCard(
                                title: 'Notlar yüklenemedi',
                                message: asyncErrorText(notesAsync.error),
                                onRetry: () =>
                                    _refresh(context, ref, course.id),
                              )
                            else
                              SizedBox(
                                height: 360,
                                child: EmptyState(
                                  icon: Icons.note_alt_outlined,
                                  title: notesAsync.isLoading
                                      ? 'Notlar yükleniyor…'
                                      : 'Henüz ders notu yok',
                                  message:
                                      'PDF\'lerini yükledikten sonra "Not Üret" ile '
                                      'Map-Reduce hattından ders notu çıkar.',
                                  action: FilledButton.icon(
                                    onPressed: () =>
                                        _generate(context, ref, course.id),
                                    icon: const Icon(
                                      Icons.auto_awesome,
                                      size: 18,
                                    ),
                                    label: const Text('İlk notu üret'),
                                  ),
                                ),
                              ),
                          ],
                        )
                      : GridView.builder(
                          physics: const AlwaysScrollableScrollPhysics(),
                          padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
                          gridDelegate:
                              const SliverGridDelegateWithMaxCrossAxisExtent(
                                maxCrossAxisExtent: 430,
                                mainAxisExtent: 196,
                                crossAxisSpacing: 14,
                                mainAxisSpacing: 14,
                              ),
                          itemCount: notes.length,
                          itemBuilder: (context, index) => _NoteCard(
                            note: notes[index],
                            courseId: course.id,
                          ),
                        ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Future<void> _generate(
    BuildContext context,
    WidgetRef ref,
    String courseId,
  ) async {
    if (!ref.read(syncControllerProvider).online) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
            'Not üretimi için sunucu bağlantısı gerekli. Çevrimdışıyken '
            'kayıtlı notları okuyabilirsin.',
          ),
        ),
      );
      return;
    }
    await showNoteGeneratorDialog(context, courseId: courseId);
  }

  Future<void> _refresh(
    BuildContext context,
    WidgetRef ref,
    String courseId,
  ) async {
    final messenger = ScaffoldMessenger.of(context);
    // Akış hatası bir sonraki dinlemede temizlenebilsin diye yeniden kurulur.
    ref.invalidate(notesProvider(courseId));
    try {
      await ref.read(noteRepositoryProvider).refresh(courseId);
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Notlar yenilenemedi: ${error.message}')),
      );
    }
  }
}

class _NoteCard extends ConsumerWidget {
  const _NoteCard({required this.note, required this.courseId});

  final Note note;
  final String courseId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    return Card(
      child: InkWell(
        borderRadius: BorderRadius.circular(18),
        onTap: () => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => NoteDetailPage(note: note, courseId: courseId),
          ),
        ),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 14, 8, 14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Text(
                      note.title,
                      style: theme.textTheme.titleMedium,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  PopupMenuButton<String>(
                    tooltip: 'Not işlemleri',
                    onSelected: (_) => _delete(context, ref),
                    itemBuilder: (_) => const [
                      PopupMenuItem(
                        value: 'delete',
                        child: ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          leading: Icon(Icons.delete_outline, size: 18),
                          title: Text('Notu sil'),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Expanded(
                child: Text(
                  note.preview,
                  maxLines: 3,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall,
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  _Tag(label: NoteFormats.label(note.format)),
                  _Tag(label: NoteFocuses.label(note.focus)),
                  _Tag(label: formatRelative(note.createdAt)),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _delete(BuildContext context, WidgetRef ref) async {
    final confirmed = await showConfirmDialog(
      context,
      title: 'Notu sil?',
      message: '"${note.title}" kalıcı olarak silinecek.',
      confirmLabel: 'Notu sil',
    );
    if (!confirmed || !context.mounted) {
      return;
    }
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(noteRepositoryProvider).delete(note);
      ref.invalidate(notesProvider(courseId));
      messenger.showSnackBar(const SnackBar(content: Text('Not silindi.')));
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Not silinemedi: ${error.message}')),
      );
    }
  }
}

class _Tag extends StatelessWidget {
  const _Tag({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.6),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(label, style: theme.textTheme.labelSmall),
    );
  }
}
