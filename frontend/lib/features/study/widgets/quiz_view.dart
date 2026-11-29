import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../common/widgets/empty_state.dart';

/// 4 şıklı mini quiz: anında doğru/yanlış vurgusu, açıklama ve skor özeti.
class QuizView extends ConsumerStatefulWidget {
  const QuizView({super.key, required this.courseId});

  final String courseId;

  @override
  ConsumerState<QuizView> createState() => _QuizViewState();
}

class _QuizViewState extends ConsumerState<QuizView> {
  int _index = 0;
  int? _selected;
  int _correct = 0;
  bool _finished = false;

  @override
  void didUpdateWidget(covariant QuizView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.courseId != widget.courseId) {
      _reset();
    }
  }

  void _reset() {
    setState(() {
      _index = 0;
      _selected = null;
      _correct = 0;
      _finished = false;
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final questions =
        ref.watch(quizProvider(widget.courseId)).valueOrNull ??
        const <QuizQuestion>[];

    if (questions.isEmpty) {
      return const EmptyState(
        icon: Icons.quiz_outlined,
        title: 'Henüz quiz sorusu yok',
        message:
            'Çalışma seti üret ile ders notlarından 4 şıklı sorular oluştur. '
            'Quiz çevrimdışı çözülebilir.',
      );
    }

    if (_finished) {
      final total = questions.length;
      final percent = total == 0 ? 0 : (_correct * 100 / total).round();
      final message = percent >= 80
          ? 'Harika! Konuya hâkimsin.'
          : percent >= 60
          ? 'İyi gidiyorsun; zayıf konuları tekrar et.'
          : 'Flashcard tekrarıyla temeli güçlendir.';
      return ListView(
        padding: const EdgeInsets.fromLTRB(20, 24, 20, 24),
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(28),
              child: Column(
                children: [
                  Icon(
                    Icons.emoji_events_outlined,
                    size: 44,
                    color: theme.colorScheme.secondary,
                  ),
                  const SizedBox(height: 12),
                  Text('Test tamamlandı', style: theme.textTheme.headlineSmall),
                  const SizedBox(height: 8),
                  Text(
                    '$_correct / $total doğru',
                    style: theme.textTheme.displayMedium,
                  ),
                  const SizedBox(height: 4),
                  Text('Başarı: %$percent', style: theme.textTheme.titleMedium),
                  const SizedBox(height: 10),
                  Text(
                    message,
                    textAlign: TextAlign.center,
                    style: theme.textTheme.bodyMedium?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                  const SizedBox(height: 20),
                  FilledButton.icon(
                    onPressed: _reset,
                    icon: const Icon(Icons.replay_rounded, size: 18),
                    label: const Text('Yeniden başla'),
                  ),
                ],
              ),
            ),
          ),
        ],
      );
    }

    final safeIndex = _index.clamp(0, questions.length - 1);
    final question = questions[safeIndex];
    final answered = _selected != null;

    return ListView(
      padding: const EdgeInsets.fromLTRB(20, 16, 20, 24),
      children: [
        Row(
          children: [
            Text(
              'Soru ${safeIndex + 1} / ${questions.length}',
              style: theme.textTheme.labelLarge,
            ),
            const Spacer(),
            Text('$_correct doğru', style: theme.textTheme.labelMedium),
          ],
        ),
        const SizedBox(height: 8),
        ClipRRect(
          borderRadius: BorderRadius.circular(999),
          child: LinearProgressIndicator(
            value: (safeIndex + (answered ? 1 : 0)) / questions.length,
          ),
        ),
        const SizedBox(height: 16),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(20),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(question.question, style: theme.textTheme.headlineSmall),
                const SizedBox(height: 16),
                for (var i = 0; i < question.options.length; i++)
                  _OptionTile(
                    letter: String.fromCharCode(65 + i),
                    text: question.options[i],
                    state: _optionState(question, i),
                    onTap: answered ? null : () => _answer(question, i),
                  ),
                if (answered) ...[
                  const SizedBox(height: 12),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: theme.colorScheme.surfaceContainerHighest
                          .withValues(alpha: 0.5),
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          _selected == question.correctIndex
                              ? 'Doğru cevap'
                              : 'Yanlış cevap — doğrusu: '
                                    '${String.fromCharCode(65 + question.correctIndex)}',
                          style: theme.textTheme.titleSmall,
                        ),
                        if (question.explanation.isNotEmpty) ...[
                          const SizedBox(height: 6),
                          Text(
                            question.explanation,
                            style: theme.textTheme.bodySmall,
                          ),
                        ],
                        if (question.sourceRef.isNotEmpty) ...[
                          const SizedBox(height: 6),
                          Text(
                            question.sourceRef,
                            style: theme.textTheme.labelSmall,
                          ),
                        ],
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
        const SizedBox(height: 14),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton.icon(
            onPressed: answered ? _next : null,
            icon: Icon(
              safeIndex == questions.length - 1
                  ? Icons.flag_outlined
                  : Icons.arrow_forward_rounded,
              size: 18,
            ),
            label: Text(
              safeIndex == questions.length - 1
                  ? 'Sonuçları gör'
                  : 'Sonraki soru',
            ),
          ),
        ),
      ],
    );
  }
  void _answer(QuizQuestion question, int index) {
    if (_selected != null) {
      return;
    }
    setState(() {
      _selected = index;
      if (index == question.correctIndex) {
        _correct += 1;
      }
    });
  }

  void _next() {
    final total = ref.read(quizProvider(widget.courseId)).valueOrNull?.length ?? 0;
    setState(() {
      if (_index >= total - 1) {
        _finished = true;
      } else {
        _index += 1;
        _selected = null;
      }
    });
  }

  _OptionState _optionState(QuizQuestion question, int index) {
    if (_selected == null) {
      return _OptionState.idle;
    }
    if (index == question.correctIndex) {
      return _OptionState.correct;
    }
    if (index == _selected) {
      return _OptionState.wrong;
    }
    return _OptionState.muted;
  }
}

enum _OptionState { idle, correct, wrong, muted }

class _OptionTile extends StatelessWidget {
  const _OptionTile({
    required this.letter,
    required this.text,
    required this.state,
    required this.onTap,
  });

  final String letter;
  final String text;
  final _OptionState state;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final (background, border, foreground, icon) = switch (state) {
      _OptionState.correct => (
        isDark ? const Color(0xFF12301B) : const Color(0xFFE7F4EA),
        const Color(0xFF2E7D32),
        isDark ? const Color(0xFFB7EBC4) : const Color(0xFF1E5E2C),
        Icons.check_circle_rounded,
      ),
      _OptionState.wrong => (
        isDark ? const Color(0xFF3A1717) : const Color(0xFFFBE7E7),
        const Color(0xFFC62828),
        isDark ? const Color(0xFFF3B0B0) : const Color(0xFF8C1D1D),
        Icons.cancel_rounded,
      ),
      _OptionState.muted => (
        theme.colorScheme.surface,
        theme.colorScheme.outlineVariant,
        theme.colorScheme.onSurfaceVariant,
        null,
      ),
      _OptionState.idle => (
        theme.colorScheme.surface,
        theme.colorScheme.outlineVariant,
        theme.colorScheme.onSurface,
        null,
      ),
    };

    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Material(
        color: background,
        borderRadius: BorderRadius.circular(12),
        child: InkWell(
          borderRadius: BorderRadius.circular(12),
          onTap: onTap,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: border),
            ),
            child: Row(
              children: [
                CircleAvatar(
                  radius: 12,
                  backgroundColor: foreground.withValues(alpha: 0.12),
                  child: Text(
                    letter,
                    style: theme.textTheme.labelMedium?.copyWith(
                      color: foreground,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    text,
                    style: theme.textTheme.bodyMedium?.copyWith(
                      color: foreground,
                    ),
                  ),
                ),
                if (icon != null) Icon(icon, size: 20, color: border),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
