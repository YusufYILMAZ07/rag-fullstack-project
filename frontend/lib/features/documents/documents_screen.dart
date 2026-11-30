import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_exception.dart';
import '../../data/models.dart';
import '../../providers/app_providers.dart';
import '../common/widgets/empty_state.dart';
import '../common/widgets/error_card.dart';
import 'widgets/document_tile.dart';

/// PDF yükleme + canlı indeksleme ekranı (seçili ders için).
class DocumentsScreen extends ConsumerStatefulWidget {
  const DocumentsScreen({super.key});

  @override
  ConsumerState<DocumentsScreen> createState() => _DocumentsScreenState();
}

class _DocumentsScreenState extends ConsumerState<DocumentsScreen> {
  bool _uploading = false;

  @override
  Widget build(BuildContext context) {
    final course = ref.watch(selectedCourseProvider);
    if (course == null) {
      return EmptyState(
        icon: Icons.menu_book_outlined,
        title: 'Önce bir ders seçin',
        message:
            'PDF yüklemek için Dersler sekmesinden bir ders oluşturun veya '
            'seçin.',
        action: FilledButton.icon(
          onPressed: () => ref.read(selectedTabProvider.notifier).state = 0,
          icon: const Icon(Icons.school_outlined, size: 18),
          label: const Text('Derslerime git'),
        ),
      );
    }

    final documentsAsync = ref.watch(documentsProvider(course.id));
    final documents = documentsAsync.valueOrNull ?? const <PdfDocument>[];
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
                  Text(course.name, style: theme.textTheme.headlineSmall),
                  const SizedBox(height: 2),
                  Text(
                    '${documents.length} PDF · indeksleme otomatik başlar',
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
              Wrap(
                spacing: 10,
                children: [
                  IconButton(
                    tooltip: 'Belgeleri yenile',
                    onPressed: () => _refresh(course),
                    icon: const Icon(Icons.refresh_rounded),
                  ),
                  FilledButton.icon(
                    onPressed: _uploading ? null : () => _pickAndUpload(course),
                    icon: _uploading
                        ? const SizedBox.square(
                            dimension: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.upload_file_rounded, size: 18),
                    label: Text(_uploading ? 'Yükleniyor…' : 'PDF Yükle'),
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
              // `drift` önbelleğinde PDF varsa tam ekran hata yerine üstte
              // kompakt bir "Yeniden Dene" şeridi gösterilir.
              if (documentsAsync.hasError && documents.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 4, 20, 10),
                  child: ErrorCard(
                    compact: true,
                    title: 'Belgeler güncellenemedi',
                    message:
                        'Yerel önbellekteki ${documents.length} PDF gösteriliyor. '
                        '${asyncErrorText(documentsAsync.error)}',
                    onRetry: () => _refresh(course),
                  ),
                ),
              Expanded(
                child: RefreshIndicator(
                  onRefresh: () => _refresh(course),
                  child: documents.isEmpty
                      ? ListView(
                          physics: const AlwaysScrollableScrollPhysics(),
                          padding: documentsAsync.hasError
                              ? const EdgeInsets.fromLTRB(20, 4, 20, 24)
                              : EdgeInsets.zero,
                          children: [
                            if (documentsAsync.hasError)
                              ErrorCard(
                                title: 'Belgeler yüklenemedi',
                                message: asyncErrorText(documentsAsync.error),
                                onRetry: () => _refresh(course),
                              )
                            else
                              SizedBox(
                                height: 360,
                                child: EmptyState(
                                  icon: Icons.upload_file_outlined,
                                  title: documentsAsync.isLoading
                                      ? 'Belgeler yükleniyor…'
                                      : 'Henüz PDF yok',
                                  message:
                                      'Ders PDF\'lerini yükle; sayfa çıkarma, OCR, '
                                      'parçalama ve indeksleme otomatik yapılır.',
                                ),
                              ),
                          ],
                        )
                      : ListView.separated(
                          physics: const AlwaysScrollableScrollPhysics(),
                          padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
                          itemCount: documents.length,
                          separatorBuilder: (_, _) =>
                              const SizedBox(height: 10),
                          itemBuilder: (context, index) =>
                              DocumentTile(document: documents[index]),
                        ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Future<void> _refresh(Course course) async {
    final messenger = ScaffoldMessenger.of(context);
    // Akış hatası bir sonraki dinlemede temizlenebilsin diye yeniden kurulur.
    ref.invalidate(documentsProvider(course.id));
    try {
      await ref.read(documentRepositoryProvider).refresh(course.id);
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Belgeler yenilenemedi: ${error.message}')),
      );
    }
  }

  Future<void> _pickAndUpload(Course course) async {
    final selection = await FilePicker.pickFiles(
      allowMultiple: true,
      type: FileType.custom,
      allowedExtensions: const ['pdf'],
      dialogTitle: 'PDF seç',
    );
    if (selection == null || selection.files.isEmpty) {
      return;
    }
    final files = selection.files;
    final paths = files
        .map((file) => file.path)
        .whereType<String>()
        .toList(growable: false);
    final skipped = files.length - paths.length;
    if (paths.isEmpty) {
      if (mounted && skipped > 0) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(
              'Seçilen dosyaların yolu okunamadı. PDF seçimini tekrar deneyin.',
            ),
          ),
        );
      }
      return;
    }
    if (!mounted) {
      return;
    }

    setState(() => _uploading = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      final uploaded = await ref
          .read(documentRepositoryProvider)
          .upload(course.id, paths);
      if (!mounted) {
        return;
      }
      ref.invalidate(documentsProvider(course.id));
      final summary = skipped == 0
          ? '${uploaded.length} PDF kuyruğa alındı; indeksleme sürüyor.'
          : '${uploaded.length} PDF kuyruğa alındı; $skipped dosya atlandı '
                '(yol okunamadı).';
      messenger.showSnackBar(SnackBar(content: Text(summary)));
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      if (error.isConflict) {
        await _showConflict(error);
      } else {
        messenger.showSnackBar(
          SnackBar(content: Text('Yükleme başarısız: ${error.message}')),
        );
      }
    } finally {
      if (mounted) {
        setState(() => _uploading = false);
      }
    }
  }

  Future<void> _showConflict(ApiException error) async {
    if (!mounted) {
      return;
    }
    final fileName = error.conflictFileName ?? 'Seçtiğiniz PDF';
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Bu PDF zaten yüklü'),
        content: Text(
          '"$fileName" dosyası bu derste daha önce yüklenmiş (SHA-256 '
          'özeti aynı). Mükerrer indekslemeyi önlemek için yükleme '
          'reddedildi.',
        ),
        actions: [
          FilledButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: const Text('Anladım'),
          ),
        ],
      ),
    );
  }
}
