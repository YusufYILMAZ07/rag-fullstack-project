import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_exception.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../../providers/sync_controller.dart';
import '../../chat/widgets/pdf_page_preview_dialog.dart';
import '../../common/widgets/error_card.dart';
import '../../common/widgets/status_chip.dart';

/// Çıkmış Soru Eşleştirici ("exam-weighted study").
///
/// Geçmiş sınav PDF'i yüklenir **veya** sorular yapıştırılır; sunucu soruları
/// mevcut hibrit getirimle (bge-m3 + BM25) ders PDF'lerine eşleştirir. Üretici
/// model çağrılmadığı için analiz saniyeler içinde döner ve veri cihazdan
/// çıkmaz.
///
/// Çıktı üç bölümdür:
/// 1. **Sınavda en çok çıkan sayfalar** — ağırlık yüzdeleriyle sıcak noktalar.
/// 2. **Soru eşleşmeleri** — her soru için en iyi 3 sayfa; tıklanınca görsel
///    PDF kanıtı ([PdfPagePreviewDialog]) açılır.
/// 3. **Kapsanmayan sorular** — slaytlarda karşılığı zayıf kalan sorular.
class ExamAnalyzerView extends ConsumerStatefulWidget {
  const ExamAnalyzerView({super.key, required this.courseId});

  final String courseId;

  @override
  ConsumerState<ExamAnalyzerView> createState() => _ExamAnalyzerViewState();
}

class _ExamAnalyzerViewState extends ConsumerState<ExamAnalyzerView> {
  final TextEditingController _questions = TextEditingController();

  String? _pdfPath;
  String _pdfName = '';
  bool _busy = false;
  String? _error;
  ExamAnalysis? _result;

  @override
  void dispose() {
    _questions.dispose();
    super.dispose();
  }

  Future<void> _pickPdf() async {
    final selection = await FilePicker.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['pdf'],
      dialogTitle: 'Çıkmış sınav PDF seç',
    );
    final file = selection?.files.firstOrNull;
    final path = file?.path;
    if (!mounted) {
      return;
    }
    if (path == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Seçilen dosyanın yolu okunamadı. Tekrar deneyin.'),
        ),
      );
      return;
    }
    setState(() {
      _pdfPath = path;
      _pdfName = file?.name ?? 'sinav.pdf';
      _error = null;
    });
  }

  void _clearPdf() {
    setState(() {
      _pdfPath = null;
      _pdfName = '';
    });
  }

  Future<void> _analyze() async {
    if (!ref.read(syncControllerProvider).online) {
      setState(
        () => _error =
            'Sınav analizi ders materyalinden getirim gerektirir; bağlantı '
            'kurulunca tekrar deneyin.',
      );
      return;
    }
    final text = _questions.text.trim();
    if (_pdfPath == null && text.isEmpty) {
      setState(
        () => _error =
            'Çıkmış sınav PDF\'i seçin veya soruları metin olarak yapıştırın.',
      );
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final result = await ref
          .read(apiClientProvider)
          .analyzeExam(
            widget.courseId,
            pdfPath: _pdfPath,
            questionsText: text,
          );
      if (mounted) {
        setState(() => _result = result);
      }
    } on ApiException catch (error) {
      if (mounted) {
        setState(() => _error = error.message);
      }
    } on Object catch (error) {
      if (mounted) {
        setState(() => _error = 'Sınav analizi başarısız: $error');
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  void _openMatch(ExamMatchPage match) {
    if (!match.canPreview) {
      return;
    }
    showPdfPagePreviewDialog(
      context,
      documentId: match.docId,
      pageNumber: match.pageNumber,
      fileName: match.fileName,
      quote: match.snippet,
    );
  }

  void _openHotspot(ExamHotspot hotspot) {
    if (!hotspot.canPreview) {
      return;
    }
    showPdfPagePreviewDialog(
      context,
      documentId: hotspot.docId,
      pageNumber: hotspot.pageNumber,
      fileName: hotspot.fileName,
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final online = ref.watch(
      syncControllerProvider.select((state) => state.online),
    );
    final result = _result;

    return ListView(
      padding: const EdgeInsets.fromLTRB(20, 16, 20, 28),
      children: [
        const _IntroCard(),
        const SizedBox(height: 14),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Wrap(
                  spacing: 10,
                  runSpacing: 10,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    OutlinedButton.icon(
                      key: const Key('exam-pick-pdf'),
                      onPressed: _busy ? null : _pickPdf,
                      icon: const Icon(Icons.upload_file_rounded, size: 18),
                      label: const Text("Sınav PDF'i seç"),
                    ),
                    if (_pdfPath != null)
                      Chip(
                        avatar: const Icon(
                          Icons.picture_as_pdf_outlined,
                          size: 16,
                        ),
                        label: Text(_pdfName, overflow: TextOverflow.ellipsis),
                        onDeleted: _busy ? null : _clearPdf,
                      )
                    else
                      Text(
                        'PDF seçilmezse yapıştırılan metin kullanılır.',
                        style: theme.textTheme.labelSmall,
                      ),
                  ],
                ),
                const SizedBox(height: 12),
                TextField(
                  key: const Key('exam-questions'),
                  controller: _questions,
                  enabled: !_busy,
                  minLines: 4,
                  maxLines: 10,
                  keyboardType: TextInputType.multiline,
                  decoration: const InputDecoration(
                    labelText: 'Soru metni (isteğe bağlı)',
                    alignLabelWithHint: true,
                    hintText:
                        '1. Türevin tanımını yazınız.\n'
                        '2. Zincir kuralını örnekle açıklayınız.',
                  ),
                ),
                const SizedBox(height: 14),
                Wrap(
                  spacing: 10,
                  runSpacing: 10,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    FilledButton.icon(
                      key: const Key('exam-analyze-button'),
                      onPressed: _busy ? null : _analyze,
                      icon: _busy
                          ? const SizedBox.square(
                              dimension: 16,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.travel_explore_rounded, size: 18),
                      label: Text(_busy ? 'Eşleştiriliyor…' : 'Analiz Et'),
                    ),
                    Text(
                      'Yerel getirim kullanılır: LLM kotası harcanmaz, '
                      'saniyeler içinde döner.',
                      style: theme.textTheme.labelSmall,
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        if (!online) ...[
          const SizedBox(height: 10),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(
                Icons.cloud_off_outlined,
                size: 16,
                color: theme.colorScheme.error,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  'Çevrimdışısın: analiz ders materyalinden getirim gerektirir.',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
            ],
          ),
        ],
        if (_error != null) ...[
          const SizedBox(height: 12),
          ErrorCard(
            compact: true,
            title: 'Sınav analizi tamamlanamadı',
            message: _error!,
            onRetry: _busy ? () {} : _analyze,
          ),
        ],
        if (result != null) ...[
          const SizedBox(height: 18),
          _ResultView(
            result: result,
            onOpenMatch: _openMatch,
            onOpenHotspot: _openHotspot,
          ),
        ],
      ],
    );
  }
}

/// Yöntemi tek cümlede anlatan giriş kartı (ilk kullanımda yol gösterir).
class _IntroCard extends StatelessWidget {
  const _IntroCard();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: theme.colorScheme.primary.withValues(alpha: 0.06),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: theme.colorScheme.primary.withValues(alpha: 0.18),
        ),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            Icons.assignment_turned_in_outlined,
            color: theme.colorScheme.primary,
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Çıkmış Soru Eşleştirici',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  "Geçmiş sınav sorularını ders PDF'lerine eşleştirir: hangi "
                  'sayfalar sınavda en çok çıkıyor ve hangi sorular slaytlarda '
                  'karşılıksız kalmış?',
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: 4),
                Text(
                  '100% offline: yalnızca yerel getirim kullanılır, model kotası '
                  'harcanmaz.',
                  style: theme.textTheme.labelSmall,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Analiz sonucu: özet rozetleri, sıcak sayfalar, eşleşmeler ve boşluklar.
class _ResultView extends StatelessWidget {
  const _ResultView({
    required this.result,
    required this.onOpenMatch,
    required this.onOpenHotspot,
  });

  final ExamAnalysis result;
  final void Function(ExamMatchPage match) onOpenMatch;
  final void Function(ExamHotspot hotspot) onOpenHotspot;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      key: const Key('exam-result'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Analiz özeti',
                  style: theme.textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: [
                    StatusChip(
                      label: '${result.questionCount} soru',
                      icon: Icons.quiz_outlined,
                    ),
                    StatusChip(
                      label: 'Kapsama %${result.coveragePct.toStringAsFixed(0)}',
                      state: result.coveragePct >= 70
                          ? ChipState.ok
                          : ChipState.warn,
                      icon: Icons.track_changes_rounded,
                    ),
                    StatusChip(
                      label: '${result.coveredCount} eşleşti',
                      state: ChipState.ok,
                      icon: Icons.check_circle_outline_rounded,
                    ),
                    StatusChip(
                      label: '${result.uncoveredQuestions.length} boşluk',
                      state: result.uncoveredQuestions.isEmpty
                          ? ChipState.neutral
                          : ChipState.warn,
                      icon: Icons.report_gmailerrorred_rounded,
                    ),
                    if (result.source == 'pdf')
                      StatusChip(
                        label: result.fileName.isEmpty ? 'PDF' : result.fileName,
                        icon: Icons.picture_as_pdf_outlined,
                      ),
                    if (result.durationMs > 0)
                      StatusChip(
                        label: '${result.durationMs} ms',
                        icon: Icons.timer_outlined,
                      ),
                  ],
                ),
                if (result.warnings.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  for (final warning in result.warnings)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 4),
                      child: Text(
                        '• $warning',
                        style: theme.textTheme.labelSmall,
                      ),
                    ),
                ],
              ],
            ),
          ),
        ),
        const SizedBox(height: 14),
        _HotspotSection(hotspots: result.hotspots, onOpen: onOpenHotspot),
        const SizedBox(height: 14),
        _MatchSection(matches: result.questionMatches, onOpen: onOpenMatch),
        if (result.uncoveredQuestions.isNotEmpty) ...[
          const SizedBox(height: 14),
          _UncoveredSection(questions: result.uncoveredQuestions),
        ],
      ],
    );
  }
}


/// "Sınavda En Çok Çıkan Sayfalar": ağırlık çubukları (tıklanınca sayfa açılır).
class _HotspotSection extends StatelessWidget {
  const _HotspotSection({required this.hotspots, required this.onOpen});

  final List<ExamHotspot> hotspots;
  final void Function(ExamHotspot hotspot) onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  Icons.local_fire_department_outlined,
                  size: 18,
                  color: theme.colorScheme.error,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'Sınavda En Çok Çıkan Sayfalar (Sıcak Noktalar)',
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Text(
                  '${hotspots.length}',
                  style: theme.textTheme.labelSmall,
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              'Ağırlık, eşleşmelerin kaçta kaçının bu sayfaya düştüğünü gösterir.',
              style: theme.textTheme.labelSmall,
            ),
            const SizedBox(height: 12),
            if (hotspots.isEmpty)
              Text(
                'Sıcak nokta bulunamadı: sorular ders materyaliyle '
                'eşleşmedi. Önce ilgili PDF\'leri yükleyin.',
                style: theme.textTheme.bodySmall,
              )
            else
              for (final hotspot in hotspots)
                _HotspotTile(
                  hotspot: hotspot,
                  onTap: hotspot.canPreview ? () => onOpen(hotspot) : null,
                ),
          ],
        ),
      ),
    );
  }
}

/// Tek sıcak sayfa: etiket + ağırlık çubuğu + yüzde.
class _HotspotTile extends StatelessWidget {
  const _HotspotTile({required this.hotspot, required this.onTap});

  final ExamHotspot hotspot;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final weight = (hotspot.weightPct / 100).clamp(0.0, 1.0);
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Material(
        color: Colors.transparent,
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          key: Key('exam-hotspot-${hotspot.pageNumber}'),
          borderRadius: BorderRadius.circular(10),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        hotspot.label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodySmall?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      '%${hotspot.weightPct.toStringAsFixed(1)}',
                      style: theme.textTheme.labelMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: weight >= 0.3
                            ? theme.colorScheme.error
                            : theme.colorScheme.primary,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: weight,
                    minHeight: 6,
                    color: weight >= 0.3
                        ? theme.colorScheme.error
                        : theme.colorScheme.primary,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  '${hotspot.hits} eşleşme · '
                  'sorular: ${hotspot.questionIndices.join(", ")}',
                  style: theme.textTheme.labelSmall,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}


/// Soru eşleşmeleri: her soru için en iyi 3 sayfa (tıklanınca kanıt açılır).
class _MatchSection extends StatelessWidget {
  const _MatchSection({required this.matches, required this.onOpen});

  final List<ExamQuestionMatch> matches;
  final void Function(ExamMatchPage match) onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  Icons.link_rounded,
                  size: 18,
                  color: theme.colorScheme.primary,
                ),
                const SizedBox(width: 8),
                Text(
                  'Soru Eşleşmeleri',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(width: 6),
                Text('${matches.length}', style: theme.textTheme.labelSmall),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              "Bir sayfaya dokunun: PDF'in o sayfası vurgulu kanıt olarak "
              'açılır.',
              style: theme.textTheme.labelSmall,
            ),
            const SizedBox(height: 10),
            for (final match in matches)
              _QuestionTile(match: match, onOpen: onOpen),
          ],
        ),
      ),
    );
  }
}

/// Tek soru: kapsama rozeti + eşleşen sayfalar (tıklanabilir).
class _QuestionTile extends StatelessWidget {
  const _QuestionTile({required this.match, required this.onOpen});

  final ExamQuestionMatch match;
  final void Function(ExamMatchPage match) onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final state = switch (match.coverage) {
      'strong' => ChipState.ok,
      'partial' => ChipState.warn,
      _ => ChipState.down,
    };
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.3),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '${match.index}.',
                style: theme.textTheme.labelLarge?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(match.question, style: theme.textTheme.bodySmall),
              ),
              const SizedBox(width: 8),
              StatusChip(label: match.coverageLabel, state: state),
            ],
          ),
          const SizedBox(height: 8),
          if (match.matches.isEmpty)
            Text(
              'Bu soru ders materyalinde bulunamadı.',
              style: theme.textTheme.labelSmall?.copyWith(
                color: theme.colorScheme.error,
              ),
            )
          else
            for (final page in match.matches)
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Material(
                  color: theme.colorScheme.primary.withValues(alpha: 0.04),
                  borderRadius: BorderRadius.circular(8),
                  child: InkWell(
                    key: Key('exam-match-${page.docId}-${page.pageNumber}'),
                    borderRadius: BorderRadius.circular(8),
                    onTap: page.canPreview ? () => onOpen(page) : null,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 8,
                        vertical: 6,
                      ),
                      child: Row(
                        children: [
                          Icon(
                            page.canPreview
                                ? Icons.image_search_rounded
                                : Icons.link_off_rounded,
                            size: 15,
                            color: page.canPreview
                                ? theme.colorScheme.primary
                                : theme.colorScheme.outline,
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              page.label,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: theme.textTheme.labelMedium?.copyWith(
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                          const SizedBox(width: 8),
                          Text(
                            page.score.toStringAsFixed(3),
                            style: theme.textTheme.labelSmall,
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
        ],
      ),
    );
  }
}


/// Slaytlarda karşılığı zayıf kalan sorular (çalışma boşlukları).
class _UncoveredSection extends StatelessWidget {
  const _UncoveredSection({required this.questions});

  final List<ExamUncoveredQuestion> questions;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  Icons.report_gmailerrorred_rounded,
                  size: 18,
                  color: theme.colorScheme.error,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'Slaytlarda Karşılığı Zayıf Sorular',
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Text('${questions.length}', style: theme.textTheme.labelSmall),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              'Bu sorular için materyalde güçlü bir eşleşme yok: ek kaynak '
              'gerekebilir.',
              style: theme.textTheme.labelSmall,
            ),
            const SizedBox(height: 10),
            for (final item in questions)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${item.index}.',
                      style: theme.textTheme.labelLarge?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: theme.colorScheme.error,
                      ),
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(item.question, style: theme.textTheme.bodySmall),
                          if (item.bestLabel.isNotEmpty)
                            Text(
                              'En yakın sayfa: ${item.bestLabel} '
                              '(${item.bestScore.toStringAsFixed(3)})',
                              style: theme.textTheme.labelSmall,
                            ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

