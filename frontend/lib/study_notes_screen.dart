import 'package:flutter/material.dart';

import 'api_service.dart';
import 'markdown_lite.dart';
import 'theme/app_theme.dart';
import 'widgets/app_scaffold.dart';
import 'widgets/entrance.dart';

/// Seçilen dersin RAG + LLM ile üretilmiş özetini ve sınav rehberini gösterir.
class StudyNotesScreen extends StatefulWidget {
  const StudyNotesScreen({super.key, required this.courseName});

  final String courseName;

  @override
  State<StudyNotesScreen> createState() => _StudyNotesScreenState();
}

class _StudyNotesScreenState extends State<StudyNotesScreen> {
  late Future<StudyNotes> _notesFuture;

  @override
  void initState() {
    super.initState();
    _notesFuture = ApiService.fetchStudyNotes(widget.courseName);
  }

  void _reload({bool refresh = false}) {
    setState(() {
      _notesFuture = ApiService.fetchStudyNotes(widget.courseName, refresh: refresh);
    });
  }

  @override
  Widget build(BuildContext context) {
    return AppScaffold(
      title: widget.courseName,
      activeCourseName: widget.courseName,
      actions: [
        _HeaderAction(
          icon: Icons.autorenew_rounded,
          tooltip: 'Notları yeniden üret',
          onTap: () => _reload(refresh: true),
        ),
      ],
      child: FutureBuilder<StudyNotes>(
        future: _notesFuture,
        builder: (context, snapshot) {
          if (snapshot.connectionState == ConnectionState.waiting) {
            return const _NotesLoading();
          }
          if (snapshot.hasError) {
            return _NotesError(
              message: snapshot.error.toString(),
              onRetry: () => _reload(),
            );
          }
          final notes = snapshot.data;
          if (notes == null) {
            return _NotesError(message: 'Ders notu alınamadı.', onRetry: () => _reload());
          }
          return _NotesView(notes: notes);
        },
      ),
    );
  }
}

class _NotesView extends StatelessWidget {
  const _NotesView({required this.notes});

  final StudyNotes notes;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final pad = constraints.maxWidth >= 900 ? AppSpacing.xl : AppSpacing.md;
        return SingleChildScrollView(
          padding: EdgeInsets.fromLTRB(pad, AppSpacing.md, pad, AppSpacing.xl),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 780),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Entrance(order: 0, child: _MetaBar(notes: notes)),
                  const SizedBox(height: AppSpacing.lg),
                  Entrance(
                    order: 1,
                    child: _NoteSection(
                      numeral: 'I',
                      icon: Icons.summarize_rounded,
                      title: 'Önemli Kısımların Özeti',
                      subtitle: 'Ünitenin bütününden damıtıldı',
                      content: notes.summary,
                      accent: Theme.of(context).colorScheme.primary,
                    ),
                  ),
                  const SizedBox(height: AppSpacing.lg),
                  Entrance(
                    order: 2,
                    child: _NoteSection(
                      numeral: 'II',
                      icon: Icons.flag_rounded,
                      title: 'Sınav Rehberi',
                      subtitle: 'Kesin bak · çıkması muhtemel · ince detaylar',
                      content: notes.examPoints,
                      accent: Theme.of(context).colorScheme.secondary,
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

class _MetaBar extends StatelessWidget {
  const _MetaBar({required this.notes});

  final StudyNotes notes;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final chips = <Widget>[
      _MetaChip(
        icon: Icons.dataset_rounded,
        label: '${notes.analyzedChunkCount}/${notes.chunkCount} bölüm analiz edildi',
      ),
      if (notes.cached)
        _MetaChip(icon: Icons.bolt_rounded, label: 'Kayıtlı sonuç')
      else
        _MetaChip(icon: Icons.auto_awesome_rounded, label: 'Yeni üretildi'),
      if (notes.generatedAt.isNotEmpty)
        _MetaChip(
          icon: Icons.schedule_rounded,
          label: notes.generatedAt.replaceFirst('T', ' '),
        ),
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(spacing: 8, runSpacing: 8, children: chips),
        if (notes.sourceFiles.isNotEmpty) ...[
          const SizedBox(height: 12),
          Row(
            children: [
              Icon(Icons.attach_file_rounded, size: 14, color: theme.colorScheme.onSurfaceVariant),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  notes.sourceFiles.join(', '),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall,
                ),
              ),
            ],
          ),
        ],
      ],
    );
  }
}

class _MetaChip extends StatelessWidget {
  const _MetaChip({required this.icon, required this.label});

  final IconData icon;
  final String label;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 7),
      decoration: BoxDecoration(
        color: theme.colorScheme.surface.withValues(alpha: 0.7),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: theme.colorScheme.outlineVariant),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 13, color: theme.colorScheme.onSurfaceVariant),
          const SizedBox(width: 6),
          Text(label, style: theme.textTheme.labelSmall?.copyWith(letterSpacing: 0.1)),
        ],
      ),
    );
  }
}

class _NoteSection extends StatelessWidget {
  const _NoteSection({
    required this.numeral,
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.content,
    required this.accent,
  });

  final String numeral;
  final IconData icon;
  final String title;
  final String subtitle;
  final String content;
  final Color accent;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    return Card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Renkli bölüm başlığı — özet ve sınav rehberini görsel olarak ayırır.
          Container(
            padding: const EdgeInsets.fromLTRB(22, 20, 22, 20),
            decoration: BoxDecoration(
              color: accent.withValues(alpha: 0.08),
              borderRadius: const BorderRadius.vertical(top: Radius.circular(AppSpacing.radiusLg)),
              border: Border(bottom: BorderSide(color: theme.colorScheme.outlineVariant)),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                SizedBox(
                  width: 40,
                  child: Text(
                    numeral,
                    textAlign: TextAlign.center,
                    style: theme.textTheme.displaySmall?.copyWith(
                      color: accent,
                      height: 1,
                    ),
                  ),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(title, style: theme.textTheme.headlineSmall?.copyWith(fontSize: 23)),
                      const SizedBox(height: 2),
                      Text(
                        subtitle,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: accent.withValues(alpha: 0.9),
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ],
                  ),
                ),
                Icon(icon, color: accent.withValues(alpha: 0.5)),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(24, 22, 24, 26),
            child: content.trim().isEmpty
                ? Text(
                    'Bu bölüm için içerik üretilemedi.',
                    style: theme.textTheme.bodyMedium?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  )
                : MarkdownLite(content, accent: accent),
          ),
        ],
      ),
    );
  }
}

class _NotesLoading extends StatelessWidget {
  const _NotesLoading();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;

    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 440),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              SizedBox(
                width: 62,
                height: 62,
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    const CircularProgressIndicator(strokeWidth: 3),
                    Icon(Icons.menu_book_rounded, color: scheme.primary, size: 24),
                  ],
                ),
              ),
              const SizedBox(height: 26),
              Text(
                'Ders notların hazırlanıyor',
                textAlign: TextAlign.center,
                style: theme.textTheme.headlineSmall,
              ),
              const SizedBox(height: 10),
              Text(
                'PDF içeriği vektör veritabanından okunuyor ve yerel Llama 3 ile özet + '
                'sınav rehberine dönüştürülüyor. İlk üretim birkaç dakika sürebilir; '
                'sonrasında sonuç saklanır ve anında açılır.',
                textAlign: TextAlign.center,
                style: theme.textTheme.bodyMedium?.copyWith(color: scheme.onSurfaceVariant),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _NotesError extends StatelessWidget {
  const _NotesError({required this.message, required this.onRetry});

  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.error_outline_rounded, size: 44, color: theme.colorScheme.error),
              const SizedBox(height: 16),
              Text('Ders notu üretilemedi', style: theme.textTheme.headlineSmall),
              const SizedBox(height: 8),
              Text(
                message,
                textAlign: TextAlign.center,
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 20),
              FilledButton.icon(
                onPressed: onRetry,
                icon: const Icon(Icons.refresh_rounded),
                label: const Text('Tekrar dene'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _HeaderAction extends StatelessWidget {
  const _HeaderAction({required this.icon, required this.tooltip, required this.onTap});

  final IconData icon;
  final String tooltip;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(left: 8),
      child: Tooltip(
        message: tooltip,
        child: Material(
          color: theme.colorScheme.surface.withValues(alpha: 0.7),
          borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
          child: InkWell(
            onTap: onTap,
            borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
            child: Padding(
              padding: const EdgeInsets.all(11),
              child: Icon(icon, size: 20, color: theme.colorScheme.onSurface),
            ),
          ),
        ),
      ),
    );
  }
}
