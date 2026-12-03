import 'package:flutter/material.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_exception.dart';
import '../../../core/theme/app_theme.dart';
import '../../../core/utils/file_saver.dart';
import '../../../core/utils/formatting.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../common/widgets/confirm_dialog.dart';
import '../common/widgets/status_chip.dart';

/// Tek ders notu: tam Markdown okuma + md/pdf dışa aktarma + silme.
class NoteDetailPage extends ConsumerStatefulWidget {
  const NoteDetailPage({super.key, required this.note, required this.courseId});

  final Note note;
  final String courseId;

  @override
  ConsumerState<NoteDetailPage> createState() => _NoteDetailPageState();
}

class _NoteDetailPageState extends ConsumerState<NoteDetailPage> {
  late Note _note;
  bool _exporting = false;

  @override
  void initState() {
    super.initState();
    _note = widget.note;
    _loadFullNote();
  }

  Future<void> _loadFullNote() async {
    final local = await ref
        .read(noteRepositoryProvider)
        .localNote(widget.note.id);
    if (local != null && local.markdown.isNotEmpty && mounted) {
      setState(() => _note = local);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(_note.title, maxLines: 1, overflow: TextOverflow.ellipsis),
        actions: [
          PopupMenuButton<String>(
            tooltip: 'Dışa aktar',
            enabled: !_exporting,
            onSelected: _export,
            itemBuilder: (_) => const [
              PopupMenuItem(
                value: 'md',
                child: ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(Icons.description_outlined, size: 18),
                  title: Text('Markdown (.md)'),
                ),
              ),
              PopupMenuItem(
                value: 'pdf',
                child: ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: Icon(Icons.picture_as_pdf_outlined, size: 18),
                  title: Text('PDF (.pdf)'),
                ),
              ),
            ],
          ),
          IconButton(
            tooltip: 'Notu sil',
            onPressed: _delete,
            icon: const Icon(Icons.delete_outline),
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(24, 18, 24, 40),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 860),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    StatusChip(label: NoteFormats.label(_note.format)),
                    StatusChip(label: NoteFocuses.label(_note.focus)),
                    if (_note.model.isNotEmpty) StatusChip(label: _note.model),
                    StatusChip(label: formatDate(_note.createdAt)),
                    if (_exporting)
                      const StatusChip(
                        label: 'Dışa aktarılıyor…',
                        state: ChipState.warn,
                      ),
                  ],
                ),
                const SizedBox(height: 16),
                Divider(color: theme.colorScheme.outlineVariant),
                const SizedBox(height: 16),
                // __MARKDOWN__
                MarkdownBody(
                  data: _note.markdown.isEmpty
                      ? '_Bu notun içeriği yerel önbellekte yok. Sunucuya '
                            'bağlanıp notları yenileyin._'
                      : _note.markdown,
                  selectable: true,
                  styleSheet: MarkdownStyleSheet(
                    p: AppTheme.reading.copyWith(
                      color: theme.colorScheme.onSurface,
                    ),
                    h1: theme.textTheme.displayMedium,
                    h2: theme.textTheme.headlineMedium,
                    h3: theme.textTheme.headlineSmall,
                    h4: theme.textTheme.titleLarge,
                    blockquoteDecoration: BoxDecoration(
                      color: theme.colorScheme.primary.withValues(alpha: 0.05),
                      border: Border(
                        left: BorderSide(
                          color: theme.colorScheme.primary,
                          width: 3,
                        ),
                      ),
                    ),
                    code: AppTheme.mono,
                    codeblockDecoration: BoxDecoration(
                      color: theme.colorScheme.surfaceContainerHighest,
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Future<void> _export(String format) async {
    setState(() => _exporting = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      final file = await ref.read(noteRepositoryProvider).export(_note, format);
      if (!mounted) {
        return;
      }
      final path = await saveExportFile(file);
      if (!mounted) {
        return;
      }
      if (path != null) {
        messenger.showSnackBar(SnackBar(content: Text('Kaydedildi: $path')));
      }
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      messenger.showSnackBar(
        SnackBar(content: Text('Dışa aktarma başarısız: ${error.message}')),
      );
    } on Object {
      if (!mounted) {
        return;
      }
      messenger.showSnackBar(
        const SnackBar(content: Text('Dosya kaydedilemedi.')),
      );
    } finally {
      if (mounted) {
        setState(() => _exporting = false);
      }
    }
  }

  Future<void> _delete() async {
    final confirmed = await showConfirmDialog(
      context,
      title: 'Notu sil?',
      message: '"${_note.title}" kalıcı olarak silinecek.',
      confirmLabel: 'Notu sil',
    );
    if (!confirmed || !mounted) {
      return;
    }
    final messenger = ScaffoldMessenger.of(context);
    final navigator = Navigator.of(context);
    try {
      await ref.read(noteRepositoryProvider).delete(_note);
      // Silme sırasında sayfa kapanmış olabilir; `pop`/`SnackBar` güvenli değil.
      if (!mounted) {
        return;
      }
      ref.invalidate(notesProvider(widget.courseId));
      navigator.pop();
      messenger.showSnackBar(const SnackBar(content: Text('Not silindi.')));
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      messenger.showSnackBar(
        SnackBar(content: Text('Not silinemedi: ${error.message}')),
      );
    }
  }
}
