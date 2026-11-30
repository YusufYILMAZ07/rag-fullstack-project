import 'package:flutter/material.dart';

import '../../../core/network/api_exception.dart';

/// `AsyncValue.error` içeriğini kullanıcıya gösterilecek metne çevirir.
String asyncErrorText(Object? error) {
  if (error == null) {
    return 'Bilinmeyen bir hata oluştu.';
  }
  if (error is ApiException) {
    return error.message;
  }
  return error.toString();
}

/// Hata durumlarını gizlemeyen ortak kart: başlık, açıklama ve "Yeniden Dene".
///
/// Ekranlar `AsyncValue.hasError` olduğunda boş listeye düşüp hatayı
/// yutmak yerine bu kartı gösterir; birincil aksiyon her zaman yeniden
/// denemedir.
class ErrorCard extends StatelessWidget {
  const ErrorCard({
    super.key,
    required this.title,
    required this.message,
    required this.onRetry,
    this.retryLabel = 'Yeniden Dene',
    this.secondaryAction,
    this.compact = false,
  });

  final String title;
  final String message;
  final VoidCallback onRetry;
  final String retryLabel;
  final Widget? secondaryAction;

  /// `true` ise liste içinde satır olarak kullanılır (ortalama/ortalanmaz).
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final card = Container(
      padding: EdgeInsets.all(compact ? 14 : 20),
      decoration: BoxDecoration(
        color: theme.colorScheme.errorContainer.withValues(alpha: 0.35),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: theme.colorScheme.error.withValues(alpha: 0.25),
        ),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            Icons.cloud_off_rounded,
            size: compact ? 20 : 24,
            color: theme.colorScheme.error,
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style:
                      (compact
                              ? theme.textTheme.titleSmall
                              : theme.textTheme.titleMedium)
                          ?.copyWith(
                            color: theme.colorScheme.onErrorContainer,
                            fontWeight: FontWeight.w700,
                          ),
                ),
                const SizedBox(height: 4),
                Text(
                  message,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onErrorContainer,
                  ),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    FilledButton.icon(
                      onPressed: onRetry,
                      icon: const Icon(Icons.refresh_rounded, size: 18),
                      label: Text(retryLabel),
                    ),
                    ?secondaryAction,
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
    if (compact) {
      return card;
    }
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 520),
        child: card,
      ),
    );
  }
}
