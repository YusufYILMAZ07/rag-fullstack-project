import 'package:flutter/material.dart';

import '../../../data/models.dart';
import 'pdf_page_preview_dialog.dart';

/// Sohbet yanıtındaki tek kaynak atfı — tıklanabilir **görsel kanıt** kartı.
///
/// Karta dokununca [showPdfPagePreviewDialog] açılır: sayfanın görüntüsü
/// sunucudan gelir ve alıntı sarı ile vurgulanır. Böylece kullanıcı yanıtın
/// gerçekten hangi PDF sayfasından üretildiğini görerek doğrular.
class CitationCard extends StatelessWidget {
  const CitationCard({super.key, required this.citation});

  final Citation citation;

  /// Sayfa numarası/ belge kimliği olmayan atıflarda (eski geçmiş kayıtları)
  /// önizleme açılamaz; kart yine okunabilir kalır.
  bool get _canPreview =>
      citation.docId.isNotEmpty && citation.pageNumber > 0;

  void _openPreview(BuildContext context) {
    showPdfPagePreviewDialog(
      context,
      documentId: citation.docId,
      pageNumber: citation.pageNumber,
      fileName: citation.fileName,
      quote: citation.snippet,
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final accent = theme.colorScheme.primary;
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Material(
        color: accent.withValues(alpha: 0.04),
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          key: Key('citation-${citation.docId}-${citation.pageNumber}'),
          borderRadius: BorderRadius.circular(10),
          onTap: _canPreview ? () => _openPreview(context) : null,
          child: Container(
            padding: const EdgeInsets.fromLTRB(10, 8, 10, 8),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: accent.withValues(alpha: 0.18)),
            ),
            child: Row(
              children: [
                Icon(Icons.article_outlined, size: 16, color: accent),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        citation.label,
                        style: theme.textTheme.labelMedium?.copyWith(
                          color: theme.colorScheme.onSurface,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      if (citation.snippet.isNotEmpty) ...[
                        const SizedBox(height: 2),
                        Tooltip(
                          message: citation.snippet,
                          child: Text(
                            citation.snippet,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: theme.textTheme.labelSmall,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                if (citation.score > 0) ...[
                  const SizedBox(width: 8),
                  Text(
                    citation.score.toStringAsFixed(2),
                    style: theme.textTheme.labelSmall,
                  ),
                ],
                const SizedBox(width: 6),
                Icon(
                  _canPreview
                      ? Icons.image_search_rounded
                      : Icons.link_off_rounded,
                  size: 16,
                  color: _canPreview ? accent : theme.colorScheme.outline,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
