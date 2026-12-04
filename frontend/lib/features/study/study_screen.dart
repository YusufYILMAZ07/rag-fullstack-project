import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_exception.dart';
import '../../data/models.dart';
import '../../providers/app_providers.dart';
import '../../providers/sync_controller.dart';
import '../common/widgets/empty_state.dart';
import '../common/widgets/error_card.dart';
import 'widgets/exam_analyzer_view.dart';
import 'widgets/feynman_view.dart';
import 'widgets/flashcard_view.dart';
import 'widgets/quiz_view.dart';

enum _StudyMode { cards, quiz, feynman, exam }

/// Çalışma Merkezi: flashcard (SM-2), mini quiz, Feynman ve çıkmış soru analizi.
class StudyScreen extends ConsumerStatefulWidget {
  const StudyScreen({super.key});

  @override
  ConsumerState<StudyScreen> createState() => _StudyScreenState();
}

class _StudyScreenState extends ConsumerState<StudyScreen> {
  _StudyMode _mode = _StudyMode.cards;

  @override
  Widget build(BuildContext context) {
    final course = ref.watch(selectedCourseProvider);
    if (course == null) {
      return EmptyState(
        icon: Icons.style_outlined,
        title: 'Önce bir ders seçin',
        message: 'Flashcard ve quiz üretmek için bir ders seçin.',
        action: FilledButton.icon(
          onPressed: () => ref.read(selectedTabProvider.notifier).state = 0,
          icon: const Icon(Icons.school_outlined, size: 18),
          label: const Text('Derslerime git'),
        ),
      );
    }

    final cardsAsync = ref.watch(flashcardsProvider(course.id));
    final quizAsync = ref.watch(quizProvider(course.id));
    final cards = cardsAsync.valueOrNull ?? const <Flashcard>[];
    final questions = quizAsync.valueOrNull ?? const <QuizQuestion>[];
    final due = cards.where((card) => card.isDue()).length;
    final theme = Theme.of(context);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 8),
          child: Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 12,
            runSpacing: 10,
            children: [
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('Çalışma Merkezi', style: theme.textTheme.headlineSmall),
                  const SizedBox(height: 2),
                  Text(
                    '${cards.length} kart · $due tekrar bekliyor · '
                    '${questions.length} quiz sorusu',
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
              Wrap(
                spacing: 10,
                children: [
                  IconButton(
                    tooltip: 'Çalışma setini yenile',
                    onPressed: () => _refresh(course.id),
                    icon: const Icon(Icons.refresh_rounded),
                  ),
                  FilledButton.icon(
                    onPressed: () => _generate(course),
                    icon: const Icon(Icons.auto_awesome, size: 18),
                    label: const Text('Üret'),
                  ),
                ],
              ),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 4, 20, 8),
          child: SegmentedButton<_StudyMode>(
            segments: const [
              ButtonSegment(
                value: _StudyMode.cards,
                icon: Icon(Icons.style_outlined, size: 18),
                label: Text('Flashcard (SM-2)'),
              ),
              ButtonSegment(
                value: _StudyMode.quiz,
                icon: Icon(Icons.quiz_outlined, size: 18),
                label: Text('Mini Quiz'),
              ),
              ButtonSegment(
                value: _StudyMode.feynman,
                icon: Icon(Icons.psychology_alt_outlined, size: 18),
                label: Text('Feynman'),
              ),
              ButtonSegment(
                value: _StudyMode.exam,
                icon: Icon(Icons.assignment_turned_in_outlined, size: 18),
                label: Text('Sınav Analizi'),
              ),
            ],
            selected: {_mode},
            onSelectionChanged: (selection) =>
                setState(() => _mode = selection.first),
          ),
        ),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Kart/soru önbelleği doluysa hata yalnızca üst şeritte gösterilir.
              if ((_mode == _StudyMode.cards || _mode == _StudyMode.quiz) &&
                  (cardsAsync.hasError || quizAsync.hasError) &&
                  (cards.isNotEmpty || questions.isNotEmpty))
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 4, 20, 10),
                  child: ErrorCard(
                    compact: true,
                    title: 'Çalışma seti güncellenemedi',
                    message:
                        'Yerel önbellekteki ${cards.length} kart ve '
                        '${questions.length} quiz sorusu gösteriliyor. '
                        '${asyncErrorText(cardsAsync.error ?? quizAsync.error)}',
                    onRetry: () => _refresh(course.id),
                  ),
                ),
              Expanded(
                child: _mode == _StudyMode.feynman
                    ? FeynmanView(courseId: course.id)
                    : _mode == _StudyMode.exam
                    ? ExamAnalyzerView(courseId: course.id)
                    : (cardsAsync.hasError || quizAsync.hasError) &&
                          cards.isEmpty &&
                          questions.isEmpty
                    ? ListView(
                        physics: const AlwaysScrollableScrollPhysics(),
                        padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
                        children: [
                          ErrorCard(
                            title: 'Çalışma seti yüklenemedi',
                            message: asyncErrorText(
                              cardsAsync.error ?? quizAsync.error,
                            ),
                            onRetry: () => _refresh(course.id),
                          ),
                        ],
                      )
                    : _mode == _StudyMode.cards
                    ? FlashcardView(courseId: course.id)
                    : QuizView(courseId: course.id),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Future<void> _refresh(String courseId) async {
    final messenger = ScaffoldMessenger.of(context);
    // Akış hatası bir sonraki dinlemede temizlenebilsin diye yeniden kurulur.
    ref.invalidate(flashcardsProvider(courseId));
    ref.invalidate(quizProvider(courseId));
    try {
      await ref.read(studyRepositoryProvider).refresh(courseId);
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Çalışma seti yenilenemedi: ${error.message}')),
      );
    }
  }

  Future<void> _generate(Course course) async {
    if (!ref.read(syncControllerProvider).online) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
            'Çalışma seti üretimi için sunucu bağlantısı gerekli. Mevcut '
            'kartlar ve quizler çevrimdışı çalışır.',
          ),
        ),
      );
      return;
    }
    final created = await showDialog<bool>(
      context: context,
      builder: (_) => _GenerateStudyDialog(course: course),
    );
    if (created == true && mounted) {
      ref.invalidate(flashcardsProvider(course.id));
      ref.invalidate(quizProvider(course.id));
      ref.invalidate(pendingReviewsProvider);
      setState(() => _mode = _StudyMode.cards);
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('Çalışma seti hazır.')));
    }
  }
}

class _GenerateStudyDialog extends ConsumerStatefulWidget {
  const _GenerateStudyDialog({required this.course});

  final Course course;

  @override
  ConsumerState<_GenerateStudyDialog> createState() =>
      _GenerateStudyDialogState();
}

class _GenerateStudyDialogState extends ConsumerState<_GenerateStudyDialog> {
  String _noteId = '';
  int _cards = 10;
  int _questions = 5;
  bool _busy = false;
  String? _error;

  Future<void> _start() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    final messenger = ScaffoldMessenger.of(context);
    try {
      final set = await ref
          .read(studyRepositoryProvider)
          .generate(
            courseId: widget.course.id,
            noteId: _noteId.isEmpty ? null : _noteId,
            cardCount: _cards,
            questionCount: _questions,
          );
      if (!mounted) {
        return;
      }
      Navigator.of(context).pop(true);
      messenger.showSnackBar(
        SnackBar(
          content: Text(
            '${set.flashcards.length} kart ve ${set.quiz.length} soru üretildi.',
          ),
        ),
      );
    } on ApiException catch (error) {
      if (mounted) {
        setState(() => _error = error.message);
      }
    } on Object catch (error) {
      if (mounted) {
        setState(() => _error = 'Üretim başarısız: $error');
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final notes =
        ref.watch(notesProvider(widget.course.id)).valueOrNull ??
        const <Note>[];

    return AlertDialog(
      title: const Text('Çalışma Seti Üret'),
      content: SizedBox(
        width: 480,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Kaynak metin ders notundan veya indekslenmiş PDF\'lerden alınır; '
              'üretim yerel modelle çalışır.',
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: 14),
            DropdownButtonFormField<String>(
              initialValue: _noteId,
              decoration: const InputDecoration(labelText: 'Kaynak'),
              items: [
                const DropdownMenuItem(
                  value: '',
                  child: Text('Dersin tüm indeksli PDF\'leri'),
                ),
                for (final note in notes)
                  DropdownMenuItem(value: note.id, child: Text(note.title)),
              ],
              onChanged: _busy
                  ? null
                  : (value) => setState(() => _noteId = value ?? ''),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: DropdownButtonFormField<int>(
                    initialValue: _cards,
                    decoration: const InputDecoration(
                      labelText: 'Flashcard sayısı',
                    ),
                    items: const [
                      DropdownMenuItem(value: 5, child: Text('5')),
                      DropdownMenuItem(value: 10, child: Text('10')),
                      DropdownMenuItem(value: 15, child: Text('15')),
                      DropdownMenuItem(value: 20, child: Text('20')),
                    ],
                    onChanged: _busy
                        ? null
                        : (value) => setState(() => _cards = value ?? 10),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: DropdownButtonFormField<int>(
                    initialValue: _questions,
                    decoration: const InputDecoration(labelText: 'Quiz sorusu'),
                    items: const [
                      DropdownMenuItem(value: 0, child: Text('Yok')),
                      DropdownMenuItem(value: 5, child: Text('5')),
                      DropdownMenuItem(value: 10, child: Text('10')),
                    ],
                    onChanged: _busy
                        ? null
                        : (value) => setState(() => _questions = value ?? 5),
                  ),
                ),
              ],
            ),
            if (_error != null) ...[
              const SizedBox(height: 12),
              Text(
                _error!,
                style: TextStyle(color: theme.colorScheme.error, fontSize: 13),
              ),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => Navigator.of(context).pop(false),
          child: const Text('Vazgeç'),
        ),
        FilledButton.icon(
          onPressed: _busy ? null : _start,
          icon: _busy
              ? const SizedBox.square(
                  dimension: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Icon(Icons.auto_awesome, size: 18),
          label: Text(_busy ? 'Üretiliyor…' : 'Üret'),
        ),
      ],
    );
  }
}
