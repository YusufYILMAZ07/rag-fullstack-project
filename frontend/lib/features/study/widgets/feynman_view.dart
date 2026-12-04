import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_exception.dart';
import '../../../core/utils/formatting.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../../providers/sync_controller.dart';
import '../../chat/widgets/citation_card.dart';
import '../../common/widgets/error_card.dart';
import '../../common/widgets/status_chip.dart';

/// Feynman Tekniği: konuyu kendi cümlelerinle anlat; sistem ders
/// materyalinden getirilen bağlamla karşılaştırıp puanlar, eksik noktaları ve
/// **kavram yanılgılarını** çıkarır.
///
/// Puanlama yalnızca sunucuda yapılır (getirim gerekir); geçmiş ise cihazda
/// önbelleklendiği için çevrimdışıyken de okunur.
class FeynmanView extends ConsumerStatefulWidget {
  const FeynmanView({super.key, required this.courseId});

  final String courseId;

  @override
  ConsumerState<FeynmanView> createState() => _FeynmanViewState();
}

class _FeynmanViewState extends ConsumerState<FeynmanView> {
  final _topic = TextEditingController();
  final _explanation = TextEditingController();
  final _explanationFocus = FocusNode();

  bool _busy = false;
  String? _error;
  FeynmanEvaluation? _result;

  @override
  void dispose() {
    _topic.dispose();
    _explanation.dispose();
    _explanationFocus.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final topic = _topic.text.trim();
    final explanation = _explanation.text.trim();
    if (topic.isEmpty || explanation.isEmpty) {
      setState(() => _error = 'Konu ve anlatım alanları boş bırakılamaz.');
      return;
    }
    if (!ref.read(syncControllerProvider).online) {
      setState(
        () => _error =
            'Değerlendirme ders materyalinden getirim gerektirir; bağlantı '
            'kurulunca tekrar deneyin. Geçmiş değerlendirmeler çevrimdışı '
            'okunabilir.',
      );
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final evaluation = await ref
          .read(feynmanRepositoryProvider)
          .evaluate(
            courseId: widget.courseId,
            topic: topic,
            explanation: explanation,
          );
      if (mounted) {
        setState(() => _result = evaluation);
      }
    } on ApiException catch (error) {
      if (mounted) {
        setState(() => _error = error.message);
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  /// Sokratik takip sorusu: aynı konuyu soruyu da kapsayarak yeniden anlatır.
  void _answerFollowUp(String question) {
    _explanation.text = '';
    _explanationFocus.requestFocus();
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          'Takip sorusunu da kapsayacak şekilde yeniden anlatın: $question',
        ),
      ),
    );
  }

  void _reset() {
    setState(() {
      _topic.clear();
      _explanation.clear();
      _result = null;
      _error = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    // Bağlantı durumunu erkenden tazele: ilk değerlendirmede yanlışlıkla
    // "çevrimdışı" uyarısı gösterilmesin.
    final online = ref.watch(
      syncControllerProvider.select((state) => state.online),
    );
    final historyAsync = ref.watch(feynmanHistoryProvider(widget.courseId));
    final history = historyAsync.valueOrNull ?? const <FeynmanEvaluation>[];

    return ListView(
      padding: const EdgeInsets.fromLTRB(20, 16, 20, 28),
      children: [
        _IntroCard(hasHistory: history.isNotEmpty),
        const SizedBox(height: 14),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                TextField(
                  key: const Key('feynman-topic'),
                  controller: _topic,
                  enabled: !_busy,
                  textInputAction: TextInputAction.next,
                  decoration: const InputDecoration(
                    labelText: 'Konu',
                    hintText: "Örn. Newton'un ikinci yasası",
                    prefixIcon: Icon(Icons.label_outline),
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  key: const Key('feynman-explanation'),
                  controller: _explanation,
                  focusNode: _explanationFocus,
                  enabled: !_busy,
                  minLines: 5,
                  maxLines: 12,
                  keyboardType: TextInputType.multiline,
                  decoration: const InputDecoration(
                    labelText: 'Anlatım',
                    alignLabelWithHint: true,
                    hintText:
                        'Konuyu hiç bilmeyen birine anlatır gibi yaz. Örnek, '
                        'formül ve nedensellik kurmaktan çekinme.',
                  ),
                ),
                const SizedBox(height: 14),
                Wrap(
                  spacing: 10,
                  runSpacing: 10,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    FilledButton.icon(
                      key: const Key('feynman-submit'),
                      onPressed: _busy ? null : _submit,
                      icon: _busy
                          ? const SizedBox.square(
                              dimension: 16,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.psychology_alt_outlined, size: 18),
                      label: Text(_busy ? 'Değerlendiriliyor…' : 'Değerlendir'),
                    ),
                    TextButton.icon(
                      onPressed: _busy ? null : _reset,
                      icon: const Icon(Icons.clear_rounded, size: 18),
                      label: const Text('Temizle'),
                    ),
                    Text(
                      "Bağlam her zaman dersin indekslenmiş PDF'lerinden gelir.",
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
                  'Çevrimdışısın: puanlama ders materyalinden getirim gerektirir, '
                  'bağlantı kurulunca yapılabilir. Geçmiş değerlendirmeler '
                  'çevrimdışı okunur.',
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
            title: 'Değerlendirme tamamlanamadı',
            message: _error!,
            onRetry: _busy ? () {} : _submit,
          ),
        ],
        if (_result != null) ...[
          const SizedBox(height: 16),
          _EvaluationResult(evaluation: _result!, onFollowUp: _answerFollowUp),
        ],
        const SizedBox(height: 18),
        _HistorySection(
          history: history,
          hasError: historyAsync.hasError,
          errorText: asyncErrorText(historyAsync.error),
          onRefresh: _refreshHistory,
          onOpen: (evaluation) => setState(() {
            _result = evaluation;
            _topic.text = evaluation.topic;
            _explanation.text = evaluation.explanation;
          }),
          onDelete: _delete,
        ),
      ],
    );
  }

  Future<void> _refreshHistory() async {
    final messenger = ScaffoldMessenger.of(context);
    ref.invalidate(feynmanHistoryProvider(widget.courseId));
    try {
      await ref.read(feynmanRepositoryProvider).refresh(widget.courseId);
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Geçmiş yenilenemedi: ${error.message}')),
      );
    }
  }

  Future<void> _delete(FeynmanEvaluation evaluation) async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(feynmanRepositoryProvider).delete(evaluation.id);
      if (mounted && _result?.id == evaluation.id) {
        setState(() => _result = null);
      }
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Kayıt silinemedi: ${error.message}')),
      );
    }
  }
}

/// Yöntemi tek cümlede anlatan giriş kartı (ilk kullanımda yol gösterir).
class _IntroCard extends StatelessWidget {
  const _IntroCard({required this.hasHistory});

  final bool hasHistory;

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
            Icons.record_voice_over_outlined,
            color: theme.colorScheme.primary,
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Feynman Tekniği',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  'Konuyu basit cümlelerle anlat; sistem ders materyalinden '
                  'getirilen sayfalarla karşılaştırıp puanı, eksik kalan '
                  'noktaları ve kavram yanılgılarını gösterir.',
                  style: theme.textTheme.bodySmall,
                ),
                if (!hasHistory) ...[
                  const SizedBox(height: 4),
                  Text(
                    'İlk değerlendirmen burada birikecek; sonuçlar cihazda '
                    'saklanır.',
                    style: theme.textTheme.labelSmall,
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Tek değerlendirmenin görsel özeti: puan halkası, ustalık rozeti, eksikler,
/// kavram yanılgıları, Sokratik soru ve kanıt sayfaları.
class _EvaluationResult extends StatelessWidget {
  const _EvaluationResult({required this.evaluation, required this.onFollowUp});

  final FeynmanEvaluation evaluation;
  final void Function(String question) onFollowUp;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final item = evaluation;
    final footer = [
      if (item.model.isNotEmpty) item.model,
      if (item.engine.isNotEmpty) item.engine,
      if (item.latencyMs > 0) '${item.latencyMs} ms',
      formatRelative(item.createdAt),
    ].join(' · ');

    return Card(
      key: const Key('feynman-result'),
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 18,
              runSpacing: 12,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                _ScoreGauge(score: item.score, mastery: item.mastery),
                ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 420),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        item.topic,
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
                            label: item.masteryLabel,
                            state: chipStateForMastery(item.mastery),
                            icon: iconForMastery(item.mastery),
                          ),
                          StatusChip(
                            label: item.passed
                                ? 'Ustalık eşiği geçildi'
                                : 'Tekrar gerekli (eşik '
                                      '${MasteryLevels.passingScore})',
                            state: item.passed ? ChipState.ok : ChipState.warn,
                          ),
                          if (item.misconceptionCount > 0)
                            StatusChip(
                              label:
                                  '${item.misconceptionCount} kavram yanılgısı',
                              state: item.severeMisconceptionCount > 0
                                  ? ChipState.down
                                  : ChipState.warn,
                              icon: Icons.report_gmailerrorred_rounded,
                            ),
                          if (item.retrievedChunks > 0)
                            StatusChip(
                              label: '${item.retrievedChunks} bağlam parçası',
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              ],
            ),
            if (item.feedback.isNotEmpty) ...[
              const SizedBox(height: 16),
              Text(item.feedback, style: theme.textTheme.bodyMedium),
            ],
            if (item.missingPoints.isNotEmpty) ...[
              const SizedBox(height: 16),
              _SectionTitle(
                icon: Icons.playlist_add_check_circle_outlined,
                title: 'Eksik kalan noktalar',
                trailing: '${item.missingPoints.length}',
                color: theme.colorScheme.tertiary,
              ),
              const SizedBox(height: 6),
              for (final point in item.missingPoints)
                _BulletLine(text: point, color: theme.colorScheme.tertiary),
            ],
            if (item.misconceptions.isNotEmpty) ...[
              const SizedBox(height: 16),
              _SectionTitle(
                icon: Icons.error_outline_rounded,
                title: 'Kavram yanılgıları',
                trailing: '${item.misconceptions.length}',
                color: theme.colorScheme.error,
              ),
              const SizedBox(height: 6),
              for (final misconception in item.misconceptions)
                _MisconceptionTile(misconception: misconception),
            ],
            if (item.followUpQuestion.isNotEmpty) ...[
              const SizedBox(height: 16),
              _FollowUpCard(
                question: item.followUpQuestion,
                onAnswer: () => onFollowUp(item.followUpQuestion),
              ),
            ],
            if (item.citations.isNotEmpty) ...[
              const SizedBox(height: 16),
              _SectionTitle(
                icon: Icons.menu_book_outlined,
                title: 'Kanıt sayfalar',
                trailing: '${item.citations.length}',
              ),
              const SizedBox(height: 4),
              for (final citation in item.citations)
                CitationCard(citation: citation),
            ],
            if (item.fallbackUsed && item.fallbackReason.isNotEmpty) ...[
              const SizedBox(height: 12),
              Text(
                'Yedek model kullanıldı: ${item.fallbackReason}',
                style: theme.textTheme.labelSmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
            if (footer.isNotEmpty) ...[
              const SizedBox(height: 10),
              Text(footer, style: theme.textTheme.labelSmall),
            ],
          ],
        ),
      ),
    );
  }
}
/// Puanı dairesel halka + sayı olarak gösterir (0–100).
class _ScoreGauge extends StatelessWidget {
  const _ScoreGauge({required this.score, required this.mastery});

  final int score;
  final String mastery;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final color = switch (mastery) {
      MasteryLevels.mastered => const Color(0xFF2E7D32),
      MasteryLevels.proficient => theme.colorScheme.primary,
      MasteryLevels.developing => const Color(0xFFB07D3C),
      _ => theme.colorScheme.error,
    };
    final clamped = score.clamp(0, 100);
    return SizedBox.square(
      dimension: 96,
      child: Stack(
        alignment: Alignment.center,
        children: [
          SizedBox.expand(
            child: CircularProgressIndicator(
              value: clamped / 100,
              strokeWidth: 8,
              strokeCap: StrokeCap.round,
              backgroundColor: theme.colorScheme.surfaceContainerHighest,
              color: color,
            ),
          ),
          Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                '$clamped',
                key: const Key('feynman-score'),
                style: theme.textTheme.headlineSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                  color: color,
                ),
              ),
              Text('/100', style: theme.textTheme.labelSmall),
            ],
          ),
        ],
      ),
    );
  }
}

/// Başlıklı bölüm etiketi: ikon + başlık + adet.
class _SectionTitle extends StatelessWidget {
  const _SectionTitle({
    required this.icon,
    required this.title,
    this.trailing = '',
    this.color,
  });

  final IconData icon;
  final String title;
  final String trailing;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final tone = color ?? theme.colorScheme.onSurface;
    return Row(
      children: [
        Icon(icon, size: 18, color: tone),
        const SizedBox(width: 8),
        Text(
          title,
          style: theme.textTheme.labelLarge?.copyWith(
            fontWeight: FontWeight.w700,
            color: tone,
          ),
        ),
        if (trailing.isNotEmpty) ...[
          const SizedBox(width: 6),
          Text(
            trailing,
            style: theme.textTheme.labelSmall?.copyWith(color: tone),
          ),
        ],
      ],
    );
  }
}

/// Madde işaretli tek satır (eksik noktalar için).
class _BulletLine extends StatelessWidget {
  const _BulletLine({required this.text, required this.color});

  final String text;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Container(
              width: 6,
              height: 6,
              decoration: BoxDecoration(color: color, shape: BoxShape.circle),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: theme.textTheme.bodySmall)),
        ],
      ),
    );
  }
}
/// Kavram yanılgısı: yanlış ifade → doğrusu, şiddet rozetiyle.
class _MisconceptionTile extends StatelessWidget {
  const _MisconceptionTile({required this.misconception});

  final Misconception misconception;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final severityState = switch (misconception.severity) {
      'high' => ChipState.down,
      'low' => ChipState.neutral,
      _ => ChipState.warn,
    };
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.errorContainer.withValues(alpha: 0.18),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: theme.colorScheme.error.withValues(alpha: 0.18),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(
                Icons.close_rounded,
                size: 16,
                color: theme.colorScheme.error,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  misconception.misconception,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              StatusChip(
                label: misconception.severityLabel,
                state: severityState,
              ),
            ],
          ),
          if (misconception.correction.isNotEmpty) ...[
            const SizedBox(height: 8),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(
                  Icons.check_rounded,
                  size: 16,
                  color: theme.colorScheme.primary,
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    misconception.correction,
                    style: theme.textTheme.bodySmall,
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

/// Sokratik takip sorusu kartı: kullanıcıyı aynı konuyu yeniden anlatmaya iter.
class _FollowUpCard extends StatelessWidget {
  const _FollowUpCard({required this.question, required this.onAnswer});

  final String question;
  final VoidCallback onAnswer;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: theme.colorScheme.secondary.withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                Icons.help_center_outlined,
                size: 18,
                color: theme.colorScheme.secondary,
              ),
              const SizedBox(width: 8),
              Text(
                'Sokratik takip sorusu',
                style: theme.textTheme.labelLarge?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(question, style: theme.textTheme.bodyMedium),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: onAnswer,
              icon: const Icon(Icons.edit_note_rounded, size: 18),
              label: const Text('Bu soruyla yeniden anlat'),
            ),
          ),
        ],
      ),
    );
  }
}

/// Ustalık düzeyini rozet durumuna çevirir.
ChipState chipStateForMastery(String mastery) => switch (mastery) {
  MasteryLevels.mastered => ChipState.ok,
  MasteryLevels.proficient => ChipState.ok,
  MasteryLevels.developing => ChipState.warn,
  _ => ChipState.down,
};

/// Ustalık düzeyine uygun ikon.
IconData iconForMastery(String mastery) => switch (mastery) {
  MasteryLevels.mastered => Icons.workspace_premium_rounded,
  MasteryLevels.proficient => Icons.verified_rounded,
  MasteryLevels.developing => Icons.trending_up_rounded,
  _ => Icons.school_outlined,
};
/// Geçmiş değerlendirmeler: yerel önbellekten gelir, çevrimdışı okunur.
class _HistorySection extends StatelessWidget {
  const _HistorySection({
    required this.history,
    required this.hasError,
    required this.errorText,
    required this.onRefresh,
    required this.onOpen,
    required this.onDelete,
  });

  final List<FeynmanEvaluation> history;
  final bool hasError;
  final String errorText;
  final VoidCallback onRefresh;
  final void Function(FeynmanEvaluation evaluation) onOpen;
  final void Function(FeynmanEvaluation evaluation) onDelete;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Icon(
              Icons.history_rounded,
              size: 18,
              color: theme.colorScheme.onSurfaceVariant,
            ),
            const SizedBox(width: 8),
            Text(
              'Değerlendirme geçmişi',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(width: 6),
            Text('${history.length}', style: theme.textTheme.labelSmall),
            const Spacer(),
            IconButton(
              tooltip: 'Geçmişi yenile',
              onPressed: onRefresh,
              icon: const Icon(Icons.sync_rounded),
            ),
          ],
        ),
        if (hasError)
          ErrorCard(
            compact: true,
            title: 'Geçmiş yenilenemedi',
            message: errorText,
            onRetry: onRefresh,
          ),
        if (history.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 14),
            child: Text(
              'Henüz değerlendirme yok. İlk anlatımını yazdığında sonuç burada '
              'listelenir.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          )
        else
          for (final evaluation in history)
            _HistoryTile(
              evaluation: evaluation,
              onOpen: () => onOpen(evaluation),
              onDelete: () => onDelete(evaluation),
            ),
      ],
    );
  }
}

/// Geçmişteki tek kayıt: puan, ustalık, yanılgı sayısı ve zaman.
class _HistoryTile extends StatelessWidget {
  const _HistoryTile({
    required this.evaluation,
    required this.onOpen,
    required this.onDelete,
  });

  final FeynmanEvaluation evaluation;
  final VoidCallback onOpen;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final item = evaluation;
    return Card(
      key: Key('feynman-history-${item.id}'),
      margin: const EdgeInsets.only(bottom: 8),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onOpen,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 12, 6, 12),
          child: Row(
            children: [
              Container(
                width: 44,
                height: 44,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: theme.colorScheme.primary.withValues(alpha: 0.08),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  '${item.score}',
                  style: theme.textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                    color: chipStateForMastery(item.mastery) == ChipState.down
                        ? theme.colorScheme.error
                        : theme.colorScheme.primary,
                  ),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      item.topic.isEmpty ? 'Konu belirtilmedi' : item.topic,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.bodyMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(
                          '${item.masteryLabel} · '
                          '${formatRelative(item.createdAt)}',
                          style: theme.textTheme.labelSmall,
                        ),
                        if (item.misconceptionCount > 0)
                          Text(
                            '${item.misconceptionCount} yanılgı',
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: theme.colorScheme.error,
                            ),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
              IconButton(
                tooltip: 'Kaydı sil',
                onPressed: onDelete,
                icon: const Icon(Icons.delete_outline_rounded, size: 20),
              ),
            ],
          ),
        ),
      ),
    );
  }
}



