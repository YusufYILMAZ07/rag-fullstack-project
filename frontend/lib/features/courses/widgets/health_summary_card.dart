import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../../providers/sync_controller.dart';
import '../../common/widgets/engine_badge.dart';
import '../../common/widgets/status_chip.dart';

/// Üstteki canlı sistem durumu: Online/Offline + Ollama + modeller +
/// ChromaDB + OCR rozetleri ve bekleyen tekrar sayısı.
class HealthSummaryCard extends ConsumerWidget {
  const HealthSummaryCard({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final sync = ref.watch(syncControllerProvider);
    final health = ref.watch(healthProvider).valueOrNull ?? sync.health;
    final pending = ref.watch(pendingReviewsProvider).valueOrNull ?? 0;
    final theme = Theme.of(context);
    final serverUrl = ref.watch(
      settingsProvider.select((settings) => settings.serverUrl),
    );

    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(18, 16, 14, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  Icons.monitor_heart_outlined,
                  size: 18,
                  color: theme.colorScheme.primary,
                ),
                const SizedBox(width: 8),
                Text('Sistem Durumu', style: theme.textTheme.titleMedium),
                const Spacer(),
                if (sync.lastCheckedAt != null)
                  Text(
                    'kontrol: ${TimeOfDay.fromDateTime(sync.lastCheckedAt!.toLocal()).format(context)}',
                    style: theme.textTheme.labelSmall,
                  ),
                IconButton(
                  tooltip: 'Yenile',
                  visualDensity: VisualDensity.compact,
                  onPressed: sync.checking
                      ? null
                      : () {
                          ref.invalidate(healthProvider);
                          ref.read(syncControllerProvider.notifier).refresh();
                        },
                  icon: sync.checking
                      ? const SizedBox.square(
                          dimension: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.refresh_rounded, size: 20),
                ),
              ],
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                StatusChip(
                  label: sync.online ? 'Çevrimiçi' : 'Çevrimdışı',
                  state: sync.online ? ChipState.ok : ChipState.down,
                  icon: sync.online
                      ? Icons.cloud_done_outlined
                      : Icons.cloud_off_outlined,
                ),
                if (health != null && health.engine.isNotEmpty)
                  EngineBadge(
                    engine: health.engine,
                    provider: health.provider,
                    model: health.engineModel,
                    fallbackUsed: health.autoFallback,
                  ),
                _chip('Ollama', health?.component('ollama')),
                _chip(
                  health?.llmModel ?? 'qwen2.5:3b',
                  health?.component('llm'),
                ),
                _chip(
                  health?.embeddingModel ?? 'bge-m3',
                  health?.component('embedding'),
                ),
                _chip('ChromaDB', health?.component('chromadb')),
                _chip('OCR', health?.component('ocr')),
                if (pending > 0)
                  StatusChip(
                    label: '$pending tekrar kuyrukta',
                    state: ChipState.warn,
                    icon: Icons.sync_problem_rounded,
                  ),
                if (sync.syncing)
                  const StatusChip(
                    label: 'Senkronize ediliyor',
                    state: ChipState.warn,
                    icon: Icons.sync_rounded,
                  ),
              ],
            ),
            const SizedBox(height: 10),
            if (health != null && health.telemetry.hasData) ...[
              Row(
                children: [
                  Icon(
                    Icons.shield_outlined,
                    size: 14,
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      health.telemetry.summaryLabel,
                      key: const Key('health-telemetry'),
                      style: theme.textTheme.labelSmall,
                    ),
                  ),
                  if (health.telemetry.lastPolicy.isNotEmpty) ...[
                    const SizedBox(width: 6),
                    Flexible(
                      child: Text(
                        health.telemetry.lastPolicy,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: theme.colorScheme.primary,
                        ),
                      ),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 6),
            ],
            Text(
              sync.online
                  ? 'Sunucu: $serverUrl'
                        '${health == null ? '' : ' · ${health.llmModeLabel} motor'}'
                  : 'Sunucuya ulaşılamıyor ($serverUrl). Yerel önbellek aktif; '
                        'notlar, sohbet geçmişi ve kartlar kullanılabilir.',
              style: theme.textTheme.bodySmall,
            ),
          ],
        ),
      ),
    );
  }

  StatusChip _chip(String label, HealthComponent? component) {
    final state = switch (component?.state) {
      'ok' => ChipState.ok,
      'degraded' => ChipState.warn,
      'down' => ChipState.down,
      _ => ChipState.neutral,
    };
    final suffix = component == null || component.state == 'ok'
        ? ''
        : component.state == 'disabled'
        ? ' (kapalı)'
        : ' (${component.state})';
    return StatusChip(
      label: '$label$suffix',
      state: state,
      icon: state == ChipState.warn
          ? Icons.warning_amber_rounded
          : state == ChipState.down
          ? Icons.error_outline_rounded
          : null,
    );
  }
}
