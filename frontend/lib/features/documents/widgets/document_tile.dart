import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_exception.dart';
import '../../../core/utils/formatting.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../common/widgets/confirm_dialog.dart';
import '../../common/widgets/status_chip.dart';

/// Tek PDF belgesi: durum rozeti, canlı indeksleme çubuğu ve silme.
class DocumentTile extends ConsumerWidget {
  const DocumentTile({super.key, required this.document});

  final PdfDocument document;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final progressProvider = documentProgressProvider(document.id);

    if (document.isProcessing) {
      ref.listen<AsyncValue<DocumentProgress>>(
        progressProvider,
        (previous, next) {
          if (next.valueOrNull?.isTerminal ?? false) {
            ref.invalidate(documentsProvider(document.courseId));
          }
        },
      );
    }

    final progress = document.isProcessing
        ? ref.watch(progressProvider).valueOrNull
        : null;
    final status = progress?.status ?? document.status;

    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 14, 8, 14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: 36,
                  height: 36,
                  decoration: BoxDecoration(
                    color: theme.colorScheme.errorContainer.withValues(
                      alpha: 0.35,
                    ),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Icon(
                    Icons.picture_as_pdf_rounded,
                    size: 20,
                    color: theme.colorScheme.error,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        document.fileName,
                        style: theme.textTheme.titleMedium,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                      const SizedBox(height: 4),
                      Wrap(
                        spacing: 10,
                        runSpacing: 4,
                        children: [
                          _Meta(
                            icon: Icons.layers_outlined,
                            label: '${document.pageCount} sayfa',
                          ),
                          _Meta(
                            icon: Icons.segment_outlined,
                            label: '${document.chunkCount} parça',
                          ),
                          if (document.ocrPages > 0)
                            _Meta(
                              icon: Icons.document_scanner_outlined,
                              label: '${document.ocrPages} OCR',
                            ),
                          _Meta(
                            icon: Icons.schedule_rounded,
                            label: formatRelative(document.createdAt),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 6),
                _StatusBadge(status: status),
                PopupMenuButton<String>(
                  tooltip: 'Belge işlemleri',
                  onSelected: (_) => _delete(context, ref),
                  itemBuilder: (_) => const [
                    PopupMenuItem(
                      value: 'delete',
                      child: ListTile(
                        dense: true,
                        contentPadding: EdgeInsets.zero,
                        leading: Icon(Icons.delete_outline, size: 18),
                        title: Text('Belgeyi sil'),
                      ),
                    ),
                  ],
                ),
              ],
            ),
            if (document.isProcessing) ...[
              const SizedBox(height: 12),
              ClipRRect(
                borderRadius: BorderRadius.circular(999),
                child: LinearProgressIndicator(
                  value: progress != null && progress.progress > 0
                      ? progress.progress
                      : null,
                ),
              ),
              const SizedBox(height: 6),
              Text(
                progress?.stageLabel ?? 'İndeksleme sürüyor…',
                style: theme.textTheme.labelSmall,
              ),
            ],
            // __TILE_REST__
            if (status == DocumentStatuses.failed) ...[
              const SizedBox(height: 10),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: theme.colorScheme.errorContainer.withValues(alpha: 0.3),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Text(
                  progress?.message.isNotEmpty == true
                      ? progress!.message
                      : document.errorMessage ?? 'İndeksleme başarısız.',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onErrorContainer,
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Future<void> _delete(BuildContext context, WidgetRef ref) async {
    final confirmed = await showConfirmDialog(
      context,
      title: 'Belgeyi sil?',
      message:
          '"${document.fileName}" ve vektör indeksi silinecek. Ders notları '
          'etkilenmez.',
      confirmLabel: 'Belgeyi sil',
    );
    if (!confirmed || !context.mounted) {
      return;
    }
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(documentRepositoryProvider).delete(document);
      ref.invalidate(documentsProvider(document.courseId));
      messenger.showSnackBar(
        SnackBar(content: Text('"${document.fileName}" silindi.')),
      );
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Belge silinemedi: ${error.message}')),
      );
    }
  }
}

class _StatusBadge extends StatelessWidget {
  const _StatusBadge({required this.status});

  final String status;

  @override
  Widget build(BuildContext context) {
    final state = switch (status) {
      DocumentStatuses.ready => ChipState.ok,
      DocumentStatuses.failed => ChipState.down,
      DocumentStatuses.indexing => ChipState.warn,
      _ => ChipState.neutral,
    };
    return StatusChip(label: DocumentStatuses.label(status), state: state);
  }
}

class _Meta extends StatelessWidget {
  const _Meta({required this.icon, required this.label});

  final IconData icon;
  final String label;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, size: 13, color: theme.colorScheme.onSurfaceVariant),
        const SizedBox(width: 4),
        Text(label, style: theme.textTheme.labelSmall),
      ],
    );
  }
}
