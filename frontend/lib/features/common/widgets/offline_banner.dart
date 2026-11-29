import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../providers/app_providers.dart';
import '../../../providers/sync_controller.dart';

/// Üstte görünen çevrimdışı / senkron durum çubuğu.
///
/// Sunucu kapalıyken uygulama çökmez: yerel önbellek aktif olduğunu ve
/// bekleyen tekrar sayısını gösterir.
class OfflineBanner extends ConsumerWidget {
  const OfflineBanner({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final sync = ref.watch(syncControllerProvider);
    final pending = ref.watch(pendingReviewsProvider).valueOrNull ?? 0;
    final offline = !sync.online && !sync.isFirstCheck;
    final syncing = sync.syncing || (sync.online && pending > 0);

    if (!offline && !syncing) {
      return const SizedBox.shrink();
    }

    final scheme = Theme.of(context).colorScheme;
    final background = offline
        ? scheme.errorContainer.withValues(alpha: 0.4)
        : scheme.tertiaryContainer.withValues(alpha: 0.45);
    final foreground = offline
        ? scheme.onErrorContainer
        : scheme.onTertiaryContainer;
    final title = offline
        ? 'Çevrimdışı Mod — Yerel Önbellek Aktif'
        : 'Tekrarlar senkronize ediliyor';
    final subtitle = offline
        ? 'Notlar, sohbet geçmişi, flashcard ve quiz yerelden çalışıyor.'
              '${pending > 0 ? ' $pending tekrar bağlantı gelince gönderilecek.' : ''}'
        : '$pending bekleyen SM-2 puanı sunucuya aktarılıyor…';

    return AnimatedSize(
      duration: const Duration(milliseconds: 200),
      alignment: Alignment.topCenter,
      child: Container(
        width: double.infinity,
        color: background,
        padding: const EdgeInsets.fromLTRB(16, 10, 12, 10),
        child: Row(
          children: [
            Icon(
              offline ? Icons.cloud_off_rounded : Icons.sync_rounded,
              size: 20,
              color: foreground,
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: Theme.of(context).textTheme.titleSmall?.copyWith(
                      color: foreground,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    subtitle,
                    style: Theme.of(
                      context,
                    ).textTheme.bodySmall?.copyWith(color: foreground),
                  ),
                ],
              ),
            ),
            if (offline)
              TextButton.icon(
                onPressed: sync.checking
                    ? null
                    : () => ref
                          .read(syncControllerProvider.notifier)
                          .refresh(),
                icon: sync.checking
                    ? const SizedBox.square(
                        dimension: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.refresh_rounded, size: 18),
                label: const Text('Yeniden dene'),
                style: TextButton.styleFrom(foregroundColor: foreground),
              )
            else
              const Padding(
                padding: EdgeInsets.only(right: 4),
                child: SizedBox.square(
                  dimension: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
              ),
          ],
        ),
      ),
    );
  }
}
