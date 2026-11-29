import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/utils/formatting.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../../providers/sync_controller.dart';
import '../../common/widgets/empty_state.dart';
import '../../common/widgets/status_chip.dart';

/// SM-2 flashcard modu: kart çevirme + 4 puanlık tekrar; tamamen çevrimdışı.
class FlashcardView extends ConsumerStatefulWidget {
  const FlashcardView({super.key, required this.courseId});

  final String courseId;

  @override
  ConsumerState<FlashcardView> createState() => _FlashcardViewState();
}

class _FlashcardViewState extends ConsumerState<FlashcardView> {
  int _index = 0;
  int _reviewed = 0;
  bool _flipped = false;
  bool _showAll = false;
  bool _busy = false;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final cards =
        ref.watch(flashcardsProvider(widget.courseId)).valueOrNull ??
        const <Flashcard>[];
    final due = cards.where((card) => card.isDue()).toList(growable: false);
    final deck = _showAll ? cards : due;
    final online = ref.watch(syncControllerProvider).online;
    final pending = ref.watch(pendingReviewsProvider).valueOrNull ?? 0;

    if (cards.isEmpty) {
      return const EmptyState(
        icon: Icons.style_outlined,
        title: 'Henüz flashcard yok',
        message:
            'Çalışma seti üret ile ders notlarından veya PDF\'lerden kart '
            'oluştur. Üretilen kartlar çevrimdışı çalışır.',
      );
    }

    if (deck.isEmpty) {
      return EmptyState(
        icon: Icons.task_alt_rounded,
        title: 'Bugünlük tekrar tamam',
        message: _reviewed > 0
            ? '$_reviewed kartı puanladın; SM-2 takvimi güncellendi ve puanlar '
                  '${online ? 'sunucuya gönderildi' : 'kuyruğa eklendi'}.'
            : 'Zamanı gelen kart yok. Tüm kartları gözden geçirebilirsin.',
        action: OutlinedButton.icon(
          onPressed: () => setState(() => _showAll = true),
          icon: const Icon(Icons.layers_outlined, size: 18),
          label: const Text('Tüm kartları çalış'),
        ),
      );
    }

    final index = _index.clamp(0, deck.length - 1);
    final card = deck[index];

    return ListView(
      padding: const EdgeInsets.fromLTRB(20, 12, 20, 24),
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            StatusChip(
              label: online ? 'Çevrimiçi' : 'Çevrimdışı — puanlar kuyrukta',
              state: online ? ChipState.ok : ChipState.warn,
              icon: online
                  ? Icons.cloud_done_outlined
                  : Icons.cloud_off_outlined,
            ),
            StatusChip(label: '${deck.length} kart', state: ChipState.neutral),
            if (_reviewed > 0)
              StatusChip(
                label: '$_reviewed puanlandı',
                state: ChipState.ok,
                icon: Icons.check_rounded,
              ),
            if (pending > 0 && !online)
              StatusChip(
                label: '$pending senkron bekliyor',
                state: ChipState.warn,
                icon: Icons.sync_problem_rounded,
              ),
            TextButton(
              onPressed: () => setState(() {
                _showAll = !_showAll;
                _index = 0;
                _flipped = false;
              }),
              child: Text(
                _showAll ? 'Yalnızca zamanı gelenler' : 'Tüm kartlar',
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        Card(
          child: InkWell(
            borderRadius: BorderRadius.circular(18),
            onTap: () => setState(() => _flipped = !_flipped),
            child: AnimatedSize(
              duration: const Duration(milliseconds: 180),
              child: Container(
                width: double.infinity,
                constraints: const BoxConstraints(minHeight: 280),
                padding: const EdgeInsets.all(24),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Text(
                          'Kart ${index + 1} / ${deck.length}',
                          style: theme.textTheme.labelMedium,
                        ),
                        const Spacer(),
                        Text(
                          _flipped ? 'Cevap' : 'Soru',
                          style: theme.textTheme.labelMedium?.copyWith(
                            color: theme.colorScheme.primary,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 18),
                    AnimatedSwitcher(
                      duration: const Duration(milliseconds: 180),
                      transitionBuilder: (child, animation) =>
                          FadeTransition(opacity: animation, child: child),
                      child: Text(
                        _flipped ? card.back : card.front,
                        key: ValueKey(_flipped),
                        style: _flipped
                            ? theme.textTheme.bodyLarge
                            : theme.textTheme.headlineSmall,
                      ),
                    ),
                    if (_flipped && card.sourceRef.isNotEmpty) ...[
                      const SizedBox(height: 16),
                      Row(
                        children: [
                          Icon(
                            Icons.menu_book_outlined,
                            size: 14,
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                          const SizedBox(width: 6),
                          Expanded(
                            child: Text(
                              card.sourceRef,
                              style: theme.textTheme.labelSmall,
                            ),
                          ),
                        ],
                      ),
                    ],
                    const SizedBox(height: 20),
                    Text(
                      '${card.scheduleLabel} · sonraki tekrar '
                      '${card.dueAt.isAfter(DateTime.now()) ? formatDate(card.dueAt) : 'şimdi'}',
                      style: theme.textTheme.labelSmall,
                    ),
                    const SizedBox(height: 6),
                    Text(
                      _flipped
                          ? 'Puanla: kalite arttıkça aralık uzar.'
                          : 'Kartı çevirmek için dokun.',
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
        const SizedBox(height: 16),
        if (!_flipped)
          Center(
            child: FilledButton.icon(
              onPressed: () => setState(() => _flipped = true),
              icon: const Icon(Icons.flip_rounded, size: 18),
              label: const Text('Cevabı göster'),
            ),
          )
        else
          Wrap(
            spacing: 10,
            runSpacing: 10,
            alignment: WrapAlignment.center,
            children: [
              _GradeButton(
                label: 'Tekrar (1)',
                color: theme.colorScheme.error,
                onPressed: _busy ? null : () => _grade(card, 1),
              ),
              _GradeButton(
                label: 'Zor (3)',
                color: theme.colorScheme.secondary,
                onPressed: _busy ? null : () => _grade(card, 3),
              ),
              _GradeButton(
                label: 'İyi (4)',
                color: theme.colorScheme.primary,
                onPressed: _busy ? null : () => _grade(card, 4),
              ),
              _GradeButton(
                label: 'Kolay (5)',
                color: const Color(0xFF2E7D32),
                onPressed: _busy ? null : () => _grade(card, 5),
              ),
            ],
          ),
      ],
    );
  }
  Future<void> _grade(Flashcard card, int quality) async {
    setState(() => _busy = true);
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(studyRepositoryProvider).review(card.id, quality);
      if (!mounted) {
        return;
      }
      setState(() {
        _reviewed += 1;
        _flipped = false;
        _index = 0;
      });
      final online = ref.read(syncControllerProvider).online;
      messenger.showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            online
                ? 'Puan kaydedildi ve sunucuya gönderildi.'
                : 'Puan yerelde kaydedildi; bağlantı gelince gönderilecek.',
          ),
        ),
      );
    } on Object catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Puan kaydedilemedi: $error')),
      );
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }
}

class _GradeButton extends StatelessWidget {
  const _GradeButton({
    required this.label,
    required this.color,
    required this.onPressed,
  });

  final String label;
  final Color color;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return OutlinedButton(
      onPressed: onPressed,
      style: OutlinedButton.styleFrom(
        foregroundColor: color,
        side: BorderSide(color: color.withValues(alpha: 0.5)),
      ),
      child: Text(label),
    );
  }
}
