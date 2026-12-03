import 'package:flutter/material.dart';

import 'status_chip.dart';

/// Yanıtı hangi motorun ürettiğini gösteren canlı rozet.
///
/// `engine` sunucudan gelir (`cloud` / `offline`); boşsa etiket gösterilmez.
class EngineBadge extends StatelessWidget {
  const EngineBadge({
    super.key,
    required this.engine,
    this.provider = '',
    this.model = '',
    this.fallbackUsed = false,
  });

  final String engine;
  final String provider;
  final String model;
  final bool fallbackUsed;

  @override
  Widget build(BuildContext context) {
    if (engine.isEmpty) {
      return const SizedBox.shrink();
    }
    final isCloud = engine == 'cloud';
    final detail = isCloud ? provider : model;
    final label = [
      isCloud ? 'Bulut' : 'Yerel',
      if (detail.isNotEmpty) detail,
      if (fallbackUsed) 'fallback',
    ].join(' · ');
    return Tooltip(
      message: isCloud
          ? 'Yanıt bulut sağlayıcısından üretildi'
          : 'Yanıt yerel Ollama modelinden üretildi',
      child: StatusChip(
        label: label,
        state: fallbackUsed
            ? ChipState.warn
            : isCloud
            ? ChipState.ok
            : ChipState.neutral,
        icon: isCloud ? Icons.cloud_queue_rounded : Icons.memory_rounded,
      ),
    );
  }
}

/// `auto` modda bulut hatası sonrası yerel modele düşüldüğünü açıklar.
class EngineFallbackNotice extends StatelessWidget {
  const EngineFallbackNotice({
    super.key,
    this.reason = '',
    this.compact = false,
  });

  final String reason;
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      width: double.infinity,
      padding: EdgeInsets.symmetric(
        horizontal: compact ? 10 : 12,
        vertical: compact ? 6 : 8,
      ),
      decoration: BoxDecoration(
        color: theme.colorScheme.tertiaryContainer.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          Icon(
            Icons.swap_horiz_rounded,
            size: 15,
            color: theme.colorScheme.onTertiaryContainer,
          ),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              reason.isEmpty
                  ? 'Bulut yanıt vermedi; yanıt yerel modelle üretildi.'
                  : 'Bulut yanıt vermedi; yerel modele geçildi ($reason).',
              style: theme.textTheme.labelSmall?.copyWith(
                color: theme.colorScheme.onTertiaryContainer,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
