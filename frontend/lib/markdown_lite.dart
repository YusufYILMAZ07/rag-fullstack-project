import 'package:flutter/material.dart';

import 'theme/app_theme.dart';

/// LLM çıktısını göstermek için küçük bir Markdown alt kümesi renderer'ı.
///
/// Uzun okuma metni serif (`Reading` = IBM Plex Serif) ile dizilir; başlıklar ve
/// etiketler sans ile. Modelden istediğimiz biçimleri destekler: `##` başlıklar,
/// `-`/`*` maddeler, `1.` numaralı maddeler ve satır içi `**kalın**`.
class MarkdownLite extends StatelessWidget {
  const MarkdownLite(this.text, {super.key, this.accent});

  final String text;

  /// Başlıkların ve madde işaretlerinin rengi. Verilmezse birincil renk kullanılır.
  final Color? accent;

  static final RegExp _headingPattern = RegExp(r'^(#{1,6})\s*(.*)$');
  static final RegExp _bulletPattern = RegExp(r'^[-*•]\s+(.*)$');
  static final RegExp _numberedPattern = RegExp(r'^(\d+)[.)]\s+(.*)$');
  static final RegExp _boldPattern = RegExp(r'\*\*(.+?)\*\*');

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final accentColor = accent ?? theme.colorScheme.primary;

    final bodyStyle = theme.textTheme.bodyLarge?.copyWith(
      fontFamily: AppTheme.readingFont,
      height: 1.7,
      fontSize: 15.5,
      color: theme.colorScheme.onSurface.withValues(alpha: 0.92),
    );

    final children = <Widget>[];
    final lines = text.replaceAll('\r\n', '\n').split('\n');
    var isFirstBlock = true;

    for (final rawLine in lines) {
      final line = rawLine.trim();

      if (line.isEmpty) {
        children.add(const SizedBox(height: 9));
        continue;
      }

      final heading = _headingPattern.firstMatch(line);
      if (heading != null) {
        final level = heading.group(1)!.length;
        final content = _stripInlineMarkers(heading.group(2)!.trim());
        if (content.isEmpty) {
          continue;
        }
        children.add(_buildHeading(theme, accentColor, level, content, isFirstBlock));
        isFirstBlock = false;
        continue;
      }

      isFirstBlock = false;

      final bullet = _bulletPattern.firstMatch(line);
      if (bullet != null) {
        children.add(_buildBullet(accentColor, null, bullet.group(1)!, bodyStyle));
        continue;
      }

      final numbered = _numberedPattern.firstMatch(line);
      if (numbered != null) {
        children.add(
          _buildBullet(accentColor, numbered.group(1)!, numbered.group(2)!, bodyStyle),
        );
        continue;
      }

      children.add(
        Padding(
          padding: const EdgeInsets.only(bottom: 6),
          child: RichText(text: TextSpan(children: _inlineSpans(line, bodyStyle))),
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    );
  }

  Widget _buildHeading(
    ThemeData theme,
    Color accent,
    int level,
    String content,
    bool isFirst,
  ) {
    final style = level <= 2
        ? theme.textTheme.titleMedium?.copyWith(
            fontWeight: FontWeight.w700,
            color: accent,
            fontSize: 16.5,
          )
        : theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700);

    return Padding(
      padding: EdgeInsets.only(top: isFirst ? 0 : 18, bottom: 8),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          if (level <= 2) ...[
            Container(
              width: 7,
              height: 7,
              decoration: BoxDecoration(color: accent, shape: BoxShape.circle),
            ),
            const SizedBox(width: 10),
          ],
          Expanded(child: Text(content, style: style)),
        ],
      ),
    );
  }

  Widget _buildBullet(
    Color accent,
    String? number,
    String content,
    TextStyle? bodyStyle,
  ) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 9, left: 2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: number == null ? 18 : 26,
            child: number == null
                ? Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Container(
                      width: 6,
                      height: 6,
                      decoration: BoxDecoration(
                        color: accent.withValues(alpha: 0.85),
                        borderRadius: BorderRadius.circular(2),
                      ),
                    ),
                  )
                : Text(
                    '$number.',
                    style: bodyStyle?.copyWith(
                      fontWeight: FontWeight.w700,
                      color: accent,
                    ),
                  ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: RichText(
              text: TextSpan(children: _inlineSpans(content.trim(), bodyStyle)),
            ),
          ),
        ],
      ),
    );
  }

  List<TextSpan> _inlineSpans(String source, TextStyle? baseStyle) {
    final spans = <TextSpan>[];
    var cursor = 0;

    for (final match in _boldPattern.allMatches(source)) {
      if (match.start > cursor) {
        spans.add(TextSpan(text: source.substring(cursor, match.start), style: baseStyle));
      }
      spans.add(
        TextSpan(
          text: match.group(1),
          style: baseStyle?.copyWith(fontWeight: FontWeight.w600),
        ),
      );
      cursor = match.end;
    }

    if (cursor < source.length) {
      spans.add(TextSpan(text: source.substring(cursor), style: baseStyle));
    }

    return spans.isEmpty ? [TextSpan(text: source, style: baseStyle)] : spans;
  }

  String _stripInlineMarkers(String source) => source.replaceAll('**', '').trim();
}
