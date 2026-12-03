import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_exception.dart';
import '../../../providers/app_providers.dart';

/// Sohbetteki kaynak atfından açılan **vurgulu PDF sayfa kanıtı** diyaloğu.
///
/// Kullanıcı `[Dosya.pdf, s. 12]` atfına dokunduğunda sayfanın görüntüsü
/// sunucudan PNG olarak çekilir; alıntının ilk kelimeleri sarı vurguyla
/// işaretlenir. Görüntü yakınlaştırılabilir ([InteractiveViewer]) ve sayfalar
/// arasında gezinilebilir.
Future<void> showPdfPagePreviewDialog(
  BuildContext context, {
  required String documentId,
  required int pageNumber,
  String fileName = '',
  String quote = '',
}) => showDialog<void>(
  context: context,
  builder: (_) => PdfPagePreviewDialog(
    documentId: documentId,
    pageNumber: pageNumber,
    fileName: fileName,
    quote: quote,
  ),
);

class PdfPagePreviewDialog extends ConsumerStatefulWidget {
  const PdfPagePreviewDialog({
    super.key,
    required this.documentId,
    required this.pageNumber,
    this.fileName = '',
    this.quote = '',
  });

  final String documentId;

  /// 1 tabanlı sayfa numarası (atıflardan geldiği gibi).
  final int pageNumber;
  final String fileName;

  /// Sayfada vurgulanacak alıntı metni (boşsa vurgu istenmez).
  final String quote;

  @override
  ConsumerState<PdfPagePreviewDialog> createState() =>
      _PdfPagePreviewDialogState();
}

class _PdfPagePreviewDialogState extends ConsumerState<PdfPagePreviewDialog> {
  /// Sayfa görüntüleri sayfa başına önbelleğe alınır: ileri/geri gezinmede
  /// aynı sayfa yeniden indirilmez (sunucu yanıtı da 1 saat önbelleklenir).
  final Map<int, Future<Uint8List>> _pages = <int, Future<Uint8List>>{};

  late int _page;
  late Future<Uint8List> _future;

  @override
  void initState() {
    super.initState();
    // Atıf sayfa numarası 0/negatif gelebilir: ilk sayfaya düşülür.
    _page = widget.pageNumber > 0 ? widget.pageNumber : 1;
    _future = _load(_page);
  }

  Future<Uint8List> _load(int page) {
    final cached = _pages[page];
    if (cached != null) {
      return cached;
    }
    final future = ref
        .read(apiClientProvider)
        .fetchPagePreview(widget.documentId, page, quote: widget.quote);
    // Hata [FutureBuilder]'da gösterilir. Buradaki sessiz dinleyici, istek
    // yeniden çizimden önce hata verse bile hatanın "sahipsiz" (uncaught)
    // sayılmasını engeller.
    unawaited(future.then<void>((_) {}, onError: (Object _) {}));
    _pages[page] = future;
    return future;
  }

  void _goTo(int page) {
    if (page < 1 || page == _page) {
      return;
    }
    setState(() {
      _page = page;
      _future = _load(page);
    });
  }

  /// Hata sonrası aynı sayfayı yeniden dener (önbellekteki hatayı düşürür).
  void _retry() {
    _pages.remove(_page);
    final future = _load(_page);
    // `setState` gövdesi Future döndürmemeli: blok gövde kullanılır.
    setState(() {
      _future = future;
    });
  }

  String get _title {
    final name = widget.fileName.trim();
    return '${name.isEmpty ? 'Belge' : name} · Sayfa $_page';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final size = MediaQuery.sizeOf(context);
    return Dialog(
      clipBehavior: Clip.antiAlias,
      insetPadding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxWidth: 860,
          maxHeight: size.height * 0.88,
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _Header(title: _title),
            if (widget.quote.trim().isNotEmpty) _QuoteBar(quote: widget.quote),
            Expanded(child: _preview(theme)),
            _Footer(
              page: _page,
              onPrevious: _page > 1 ? () => _goTo(_page - 1) : null,
              onNext: () => _goTo(_page + 1),
              onClose: () => Navigator.of(context).maybePop(),
            ),
          ],
        ),
      ),
    );
  }

  Widget _preview(ThemeData theme) {
    return ColoredBox(
      color: theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.35),
      child: FutureBuilder<Uint8List>(
        future: _future,
        builder: (context, snapshot) {
          if (snapshot.hasError) {
            return _PreviewError(error: snapshot.error!, onRetry: _retry);
          }
          final bytes = snapshot.data;
          if (bytes == null) {
            return const Center(
              child: SizedBox.square(
                dimension: 26,
                child: CircularProgressIndicator(strokeWidth: 2.5),
              ),
            );
          }
          return InteractiveViewer(
            key: const Key('pdf-preview-viewer'),
            minScale: 0.8,
            maxScale: 5,
            boundaryMargin: const EdgeInsets.all(48),
            child: Center(
              child: Image.memory(
                bytes,
                key: const Key('pdf-preview-image'),
                fit: BoxFit.contain,
                // Sayfa değişirken önceki kare korunur: ekran titremez.
                gaplessPlayback: true,
                filterQuality: FilterQuality.medium,
              ),
            ),
          );
        },
      ),
    );
  }
}

class _Header extends StatelessWidget {
  const _Header({required this.title});

  final String title;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 6, 8),
      child: Row(
        children: [
          Icon(
            Icons.picture_as_pdf_outlined,
            size: 18,
            color: theme.colorScheme.primary,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              title,
              key: const Key('pdf-preview-title'),
              style: theme.textTheme.titleSmall,
              overflow: TextOverflow.ellipsis,
            ),
          ),
          IconButton(
            tooltip: 'Kapat',
            visualDensity: VisualDensity.compact,
            onPressed: () => Navigator.of(context).maybePop(),
            icon: const Icon(Icons.close_rounded, size: 18),
          ),
        ],
      ),
    );
  }
}

class _QuoteBar extends StatelessWidget {
  const _QuoteBar({required this.quote});

  final String quote;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      color: Colors.amber.withValues(alpha: 0.20),
      padding: const EdgeInsets.fromLTRB(16, 6, 16, 6),
      child: Row(
        children: [
          Icon(Icons.brush_rounded, size: 14, color: Colors.amber.shade900),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              quote,
              // Uzun alıntılarda da metnin çoğu görünsün: kanıt bağlamı korunur.
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.labelSmall,
            ),
          ),
        ],
      ),
    );
  }
}

class _Footer extends StatelessWidget {
  const _Footer({
    required this.page,
    required this.onPrevious,
    required this.onNext,
    required this.onClose,
  });

  final int page;
  final VoidCallback? onPrevious;
  final VoidCallback onNext;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 4, 12, 8),
      child: Row(
        children: [
          IconButton(
            tooltip: 'Önceki sayfa',
            onPressed: onPrevious,
            icon: const Icon(Icons.chevron_left_rounded),
          ),
          Text(
            'Sayfa $page',
            key: const Key('pdf-preview-page-label'),
            style: theme.textTheme.labelMedium,
          ),
          IconButton(
            tooltip: 'Sonraki sayfa',
            onPressed: onNext,
            icon: const Icon(Icons.chevron_right_rounded),
          ),
          const SizedBox(width: 4),
          Expanded(
            child: Text(
              'Yakınlaştırmak için görüntüyü sıkıştırın veya kaydırın.',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.labelSmall,
            ),
          ),
          TextButton(onPressed: onClose, child: const Text('Kapat')),
        ],
      ),
    );
  }
}

class _PreviewError extends StatelessWidget {
  const _PreviewError({required this.error, required this.onRetry});

  final Object error;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final apiError = error is ApiException ? error as ApiException : null;
    // Ağ hatasında "çevrimdışısın" uyarısı: kanıt görüntüsü sunucuda üretilir.
    final offline = apiError?.isNetworkError ?? false;
    final message = apiError?.message ?? 'Sayfa önizlemesi yüklenemedi.';
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              offline
                  ? Icons.wifi_off_rounded
                  : Icons.image_not_supported_outlined,
              size: 30,
              color: theme.colorScheme.error,
            ),
            const SizedBox(height: 10),
            Text(
              offline ? 'Çevrimdışısın' : 'Kanıt görüntüsü açılamadı',
              style: theme.textTheme.titleSmall,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 4),
            Text(
              offline
                  ? 'Sayfa kanıtı sunucuda üretilir; bağlantı kurulunca '
                        'yeniden deneyin.'
                  : message,
              style: theme.textTheme.bodySmall,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 10),
            TextButton.icon(
              onPressed: onRetry,
              icon: const Icon(Icons.refresh_rounded, size: 18),
              label: const Text('Yeniden dene'),
            ),
          ],
        ),
      ),
    );
  }
}
