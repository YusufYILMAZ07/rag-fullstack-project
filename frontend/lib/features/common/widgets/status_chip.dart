import 'package:flutter/material.dart';

enum ChipState { ok, warn, down, neutral }

/// Sağlık/çevrimiçi rozetleri: renk + kısa etiket.
class StatusChip extends StatelessWidget {
  const StatusChip({
    super.key,
    required this.label,
    this.state = ChipState.neutral,
    this.icon,
  });

  final String label;
  final ChipState state;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final (background, foreground, dot) = switch (state) {
      ChipState.ok => (
        isDark ? const Color(0xFF12301B) : const Color(0xFFE7F4EA),
        isDark ? const Color(0xFF9BE7AE) : const Color(0xFF1E5E2C),
        const Color(0xFF2E7D32),
      ),
      ChipState.warn => (
        isDark ? const Color(0xFF3A2C10) : const Color(0xFFFDF2DB),
        isDark ? const Color(0xFFF2CE86) : const Color(0xFF7A5200),
        const Color(0xFFB07D3C),
      ),
      ChipState.down => (
        isDark ? const Color(0xFF3A1717) : const Color(0xFFFBE7E7),
        isDark ? const Color(0xFFF3A6A6) : const Color(0xFF8C1D1D),
        const Color(0xFFC62828),
      ),
      ChipState.neutral => (
        Theme.of(context).colorScheme.surfaceContainerHighest,
        Theme.of(context).colorScheme.onSurfaceVariant,
        Theme.of(context).colorScheme.outline,
      ),
    };

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (icon != null)
            Icon(icon, size: 13, color: foreground)
          else
            Container(
              width: 7,
              height: 7,
              decoration: BoxDecoration(color: dot, shape: BoxShape.circle),
            ),
          const SizedBox(width: 6),
          Text(
            label,
            style: Theme.of(context).textTheme.labelSmall?.copyWith(
              color: foreground,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}
