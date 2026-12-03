import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_exception.dart';
import '../../core/utils/formatting.dart';
import '../../data/models.dart';
import '../../providers/app_providers.dart';
import '../../providers/sync_controller.dart';
import '../common/widgets/confirm_dialog.dart';
import '../common/widgets/empty_state.dart';
import '../common/widgets/engine_badge.dart';

/// Kaynak atıflı RAG sohbeti: canlı SSE yanıtı + offline geçmiş.
class ChatScreen extends ConsumerStatefulWidget {
  const ChatScreen({super.key});

  @override
  ConsumerState<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends ConsumerState<ChatScreen> {
  final TextEditingController _input = TextEditingController();
  final ScrollController _scroll = ScrollController();
  StreamSubscription<ChatStreamEvent>? _subscription;
  String? _sessionId;
  bool _streaming = false;

  /// Akan yanıt metni; her token'da yalnızca aktif balon yeniden çizilir.
  final ValueNotifier<String> _draft = ValueNotifier<String>('');
  List<Citation> _citations = const [];
  String? _error;

  /// Canlı motor rozeti: `meta` gelince mod, `done` gelince kesin arka uç.
  String _engine = '';
  String _engineProvider = '';
  String _engineModel = '';
  bool _fallbackUsed = false;
  String _fallbackReason = '';

  @override
  void dispose() {
    _subscription?.cancel();
    _draft.dispose();
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _send(Course course) async {
    final question = _input.text.trim();
    if (question.length < 2 || _streaming) {
      return;
    }
    if (!ref.read(syncControllerProvider).online) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Sohbet için sunucu bağlantısı gerekli.')),
      );
      return;
    }
    await _subscription?.cancel();
    _subscription = null;
    _input.clear();
    _draft.value = '';
    setState(() {
      _streaming = true;
      _citations = const [];
      _error = null;
      _engine = '';
      _engineProvider = '';
      _engineModel = '';
      _fallbackUsed = false;
      _fallbackReason = '';
    });
    _scrollToBottom(force: true);

    _subscription = ref
        .read(chatRepositoryProvider)
        .askStream(
          courseId: course.id,
          question: question,
          sessionId: _sessionId,
        )
        .listen(
          (event) {
            if (!mounted) {
              return;
            }
            switch (event) {
              case final ChatMetaEvent meta:
                _sessionId = meta.sessionId ?? _sessionId;
                setState(() {
                  _engine = meta.engine;
                  _engineModel = meta.model;
                });
              case final ChatCitationsEvent citations:
                setState(() => _citations = citations.citations);
              case final ChatTokenEvent token:
                _draft.value += token.text;
                _scrollToBottom();
              case final ChatDoneEvent done:
                if (done.sessionId.isNotEmpty) {
                  _sessionId = done.sessionId;
                }
                setState(() {
                  if (done.citations.isNotEmpty) {
                    _citations = done.citations;
                  }
                  if (done.engine.isNotEmpty) {
                    _engine = done.engine;
                  }
                  if (done.provider.isNotEmpty) {
                    _engineProvider = done.provider;
                  }
                  if (done.model.isNotEmpty) {
                    _engineModel = done.model;
                  }
                  _fallbackUsed = done.fallbackUsed;
                  _fallbackReason = done.fallbackReason;
                });
              case final ChatErrorEvent error:
                setState(() {
                  _error = error.message;
                  _streaming = false;
                });
                _restoreInput(question);
            }
          },
          onError: (Object error) {
            if (!mounted) {
              return;
            }
            setState(() {
              _streaming = false;
              _error = error is ApiException
                  ? error.message
                  : 'Yanıt alınamadı: $error';
            });
            _restoreInput(question);
          },
          onDone: () {
            if (!mounted) {
              return;
            }
            setState(() {
              _streaming = false;
              _citations = const [];
            });
            _draft.value = '';
            _scrollToBottom();
          },
        );
  }

  /// Ağ/sunucu hatasında kullanıcının sorusunu giriş kutusuna geri koyar.
  void _restoreInput(String question) {
    if (_input.text.trim().isNotEmpty) {
      // Kullanıcı bu arada yeni bir şey yazdıysa üzerine yazma.
      return;
    }
    _input.text = question;
    _input.selection = TextSelection.collapsed(offset: question.length);
  }

  /// Akan yanıtı kullanıcı isteğiyle durdurur; yarım yanıt kaydedilmez.
  Future<void> _stopStreaming() async {
    final subscription = _subscription;
    _subscription = null;
    await subscription?.cancel();
    if (!mounted) {
      return;
    }
    setState(() {
      _streaming = false;
      _citations = const [];
    });
    _draft.value = '';
    final course = ref.read(selectedCourseProvider);
    if (course != null) {
      ref.invalidate(chatHistoryProvider(course.id));
    }
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(const SnackBar(content: Text('Yanıt akışı durduruldu.')));
  }

  Future<void> _clearHistory(Course course) async {
    final confirmed = await showConfirmDialog(
      context,
      title: 'Sohbet geçmişini temizle?',
      message:
          '"${course.name}" dersinin tüm soru-cevap geçmişi silinecek '
          '(sunucu ve yerel önbellek).',
      confirmLabel: 'Temizle',
    );
    if (!confirmed || !mounted) {
      return;
    }
    final messenger = ScaffoldMessenger.of(context);
    try {
      await _subscription?.cancel();
      _subscription = null;
      await ref.read(chatRepositoryProvider).clear(course.id);
      if (!mounted) {
        return;
      }
      // Oturum kimliği sıfırlanır; yeni sorular temiz bir oturum açar.
      setState(() {
        _sessionId = null;
        _streaming = false;
        _citations = const [];
        _error = null;
      });
      _draft.value = '';
      ref.invalidate(chatHistoryProvider(course.id));
      messenger.showSnackBar(
        const SnackBar(content: Text('Sohbet geçmişi temizlendi.')),
      );
    } on ApiException catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Geçmiş temizlenemedi: ${error.message}')),
      );
    } on Object catch (error) {
      messenger.showSnackBar(
        SnackBar(content: Text('Geçmiş temizlenemedi: $error')),
      );
    }
  }

  /// Listenin en altına yakın mı? (küçük tolerans: 80 px)
  bool _isNearBottom() {
    if (!_scroll.hasClients) {
      return true;
    }
    final position = _scroll.position;
    return position.maxScrollExtent - position.pixels < 80;
  }

  /// Akış sırasında yalnızca kullanıcı zaten en alttaysa kaydırır; `force`
  /// ile yeni soru gönderiminde her zaman en alta iner.
  void _scrollToBottom({bool force = false}) {
    if (!force && !_isNearBottom()) {
      return;
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scroll.hasClients) {
        return;
      }
      _scroll.animateTo(
        _scroll.position.maxScrollExtent,
        duration: const Duration(milliseconds: 220),
        curve: Curves.easeOut,
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    final course = ref.watch(selectedCourseProvider);
    if (course == null) {
      return EmptyState(
        icon: Icons.forum_outlined,
        title: 'Önce bir ders seçin',
        message:
            'Kaynak atıflı soru-cevap için Dersler sekmesinden bir ders seçin.',
        action: FilledButton.icon(
          onPressed: () => ref.read(selectedTabProvider.notifier).state = 0,
          icon: const Icon(Icons.school_outlined, size: 18),
          label: const Text('Derslerime git'),
        ),
      );
    }

    final turns =
        ref.watch(chatHistoryProvider(course.id)).valueOrNull ??
        const <ChatTurn>[];
    final online = ref.watch(syncControllerProvider).online;
    final theme = Theme.of(context);
    final itemCount = turns.length + (_streaming ? 1 : 0);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 10, 12, 4),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Icon(
                    Icons.forum_outlined,
                    size: 18,
                    color: theme.colorScheme.primary,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Sohbet Geçmişi',
                      style: theme.textTheme.titleMedium,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  TextButton.icon(
                    onPressed: turns.isEmpty
                        ? null
                        : () => _clearHistory(course),
                    icon: const Icon(Icons.delete_sweep_outlined, size: 18),
                    label: const Text('Geçmişi temizle'),
                  ),
                ],
              ),
              Padding(
                padding: const EdgeInsets.only(left: 26, bottom: 4),
                child: Wrap(
                  spacing: 10,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Text(
                      '${turns.length} mesaj',
                      style: theme.textTheme.bodySmall,
                    ),
                    if (_engine.isNotEmpty)
                      EngineBadge(
                        engine: _engine,
                        provider: _engineProvider,
                        model: _engineModel,
                        fallbackUsed: _fallbackUsed,
                      ),
                    if (!online)
                      Text(
                        'çevrimdışı',
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: theme.colorScheme.error,
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ),
        ),
        Expanded(
          child: turns.isEmpty && !_streaming
              ? EmptyState(
                  icon: Icons.question_answer_outlined,
                  title: 'Dersinin PDF\'lerine sor',
                  message:
                      'Sorular yalnızca yüklediğin belgelerden yanıtlanır; '
                      'her yanıt [Dosya.pdf, s. X] atıflarıyla gelir. Geçmiş '
                      'çevrimdışıyken de okunur.',
                )
              : ListView.builder(
                  controller: _scroll,
                  padding: const EdgeInsets.fromLTRB(20, 8, 20, 12),
                  itemCount: itemCount,
                  itemBuilder: (context, index) {
                    if (_streaming && index == turns.length) {
                      return _StreamingBubble(
                        draft: _draft,
                        citations: _citations,
                        engine: _engine,
                        provider: _engineProvider,
                        model: _engineModel,
                      );
                    }
                    return _MessageBubble(turn: turns[index]);
                  },
                ),
        ),
        if (_fallbackUsed && _streaming == false)
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
            child: EngineFallbackNotice(reason: _fallbackReason, compact: true),
          ),
        if (_error != null)
          Container(
            width: double.infinity,
            color: theme.colorScheme.errorContainer.withValues(alpha: 0.4),
            padding: const EdgeInsets.fromLTRB(16, 8, 8, 8),
            child: Row(
              children: [
                Icon(
                  Icons.error_outline,
                  size: 18,
                  color: theme.colorScheme.onErrorContainer,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _error!,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onErrorContainer,
                    ),
                  ),
                ),
                IconButton(
                  visualDensity: VisualDensity.compact,
                  onPressed: () => setState(() => _error = null),
                  icon: const Icon(Icons.close_rounded, size: 18),
                ),
              ],
            ),
          ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Expanded(
                child: TextField(
                  controller: _input,
                  enabled: online && !_streaming,
                  minLines: 1,
                  maxLines: 4,
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) => _send(course),
                  decoration: InputDecoration(
                    hintText: online
                        ? 'Dersin PDF\'lerine soru sor…'
                        : 'Çevrimdışı — yalnızca geçmiş okunabilir',
                    prefixIcon: const Icon(Icons.search_rounded, size: 20),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              if (_streaming)
                FilledButton.icon(
                  onPressed: _stopStreaming,
                  style: FilledButton.styleFrom(
                    backgroundColor: theme.colorScheme.errorContainer,
                    foregroundColor: theme.colorScheme.onErrorContainer,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 16,
                      vertical: 16,
                    ),
                  ),
                  icon: const Icon(Icons.stop_rounded, size: 20),
                  label: const Text('Durdur'),
                )
              else
                FilledButton(
                  onPressed: online ? () => _send(course) : null,
                  style: FilledButton.styleFrom(
                    padding: const EdgeInsets.all(16),
                    shape: const CircleBorder(),
                  ),
                  child: const Icon(Icons.send_rounded, size: 20),
                ),
            ],
          ),
        ),
      ],
    );
  }
  // __WIDGETS__
}

class _MessageBubble extends StatelessWidget {
  const _MessageBubble({required this.turn});

  final ChatTurn turn;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isUser = turn.isUser;
    return Align(
      alignment: isUser ? Alignment.centerRight : Alignment.centerLeft,
      child: Container(
        constraints: const BoxConstraints(maxWidth: 780),
        margin: const EdgeInsets.only(bottom: 12),
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
        decoration: BoxDecoration(
          color: isUser
              ? theme.colorScheme.primaryContainer.withValues(alpha: 0.5)
              : theme.colorScheme.surface,
          borderRadius: BorderRadius.only(
            topLeft: const Radius.circular(16),
            topRight: const Radius.circular(16),
            bottomLeft: Radius.circular(isUser ? 16 : 4),
            bottomRight: Radius.circular(isUser ? 4 : 16),
          ),
          border: Border.all(color: theme.colorScheme.outlineVariant),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              isUser ? 'Sen' : 'Asistan',
              style: theme.textTheme.labelSmall?.copyWith(
                fontWeight: FontWeight.w700,
                color: isUser
                    ? theme.colorScheme.onPrimaryContainer
                    : theme.colorScheme.primary,
              ),
            ),
            const SizedBox(height: 6),
            if (isUser)
              SelectableText(turn.content, style: theme.textTheme.bodyMedium)
            else
              MarkdownBody(
                data: turn.content,
                selectable: true,
                styleSheet: MarkdownStyleSheet(
                  p: theme.textTheme.bodyMedium,
                  h1: theme.textTheme.titleLarge,
                  h2: theme.textTheme.titleMedium,
                  h3: theme.textTheme.titleSmall,
                ),
              ),
            if (!isUser && turn.citations.isNotEmpty)
              _CitationList(citations: turn.citations),
            const SizedBox(height: 6),
            Text(
              formatRelative(turn.createdAt),
              style: theme.textTheme.labelSmall,
            ),
          ],
        ),
      ),
    );
  }
}

class _StreamingBubble extends StatelessWidget {
  const _StreamingBubble({
    required this.draft,
    required this.citations,
    this.engine = '',
    this.provider = '',
    this.model = '',
  });

  /// Yalnızca bu `ValueListenable` dinlenir: her token'da tüm sohbet listesi
  /// değil, sadece aktif yanıt balonu yeniden çizilir.
  final ValueListenable<String> draft;
  final List<Citation> citations;
  final String engine;
  final String provider;
  final String model;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Align(
      alignment: Alignment.centerLeft,
      child: Container(
        constraints: const BoxConstraints(maxWidth: 780),
        margin: const EdgeInsets.only(bottom: 12),
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
        decoration: BoxDecoration(
          color: theme.colorScheme.surface,
          borderRadius: const BorderRadius.only(
            topLeft: Radius.circular(16),
            topRight: Radius.circular(16),
            bottomLeft: Radius.circular(4),
            bottomRight: Radius.circular(16),
          ),
          border: Border.all(color: theme.colorScheme.outlineVariant),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 8,
              runSpacing: 4,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.auto_awesome,
                      size: 14,
                      color: theme.colorScheme.primary,
                    ),
                    const SizedBox(width: 6),
                    Text(
                      'Asistan',
                      style: theme.textTheme.labelSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: theme.colorScheme.primary,
                      ),
                    ),
                  ],
                ),
                if (engine.isNotEmpty)
                  EngineBadge(engine: engine, provider: provider, model: model),
              ],
            ),
            const SizedBox(height: 6),
            ValueListenableBuilder<String>(
              valueListenable: draft,
              builder: (context, content, _) {
                if (content.isEmpty) {
                  return Row(
                    children: [
                      const SizedBox.square(
                        dimension: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      ),
                      const SizedBox(width: 10),
                      Text(
                        'Kaynaklar taranıyor…',
                        style: theme.textTheme.bodySmall,
                      ),
                    ],
                  );
                }
                return MarkdownBody(
                  data: content,
                  selectable: true,
                  styleSheet: MarkdownStyleSheet(
                    p: theme.textTheme.bodyMedium,
                    h1: theme.textTheme.titleLarge,
                    h2: theme.textTheme.titleMedium,
                    h3: theme.textTheme.titleSmall,
                  ),
                );
              },
            ),
            if (citations.isNotEmpty) _CitationList(citations: citations),
            const SizedBox(height: 6),
            Row(
              children: [
                const SizedBox.square(
                  dimension: 12,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
                const SizedBox(width: 8),
                Text('yanıt akıyor…', style: theme.textTheme.labelSmall),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _CitationList extends StatelessWidget {
  const _CitationList({required this.citations});

  final List<Citation> citations;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const SizedBox(height: 10),
        Row(
          children: [
            Icon(
              Icons.menu_book_outlined,
              size: 14,
              color: theme.colorScheme.primary,
            ),
            const SizedBox(width: 6),
            Text(
              'Kaynaklar (${citations.length})',
              style: theme.textTheme.labelMedium?.copyWith(
                color: theme.colorScheme.primary,
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        for (final citation in citations) _CitationCard(citation: citation),
      ],
    );
  }
}

class _CitationCard extends StatelessWidget {
  const _CitationCard({required this.citation});

  final Citation citation;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      margin: const EdgeInsets.only(bottom: 6),
      decoration: BoxDecoration(
        color: theme.colorScheme.primary.withValues(alpha: 0.04),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: theme.colorScheme.primary.withValues(alpha: 0.18),
        ),
      ),
      child: Theme(
        data: theme.copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          tilePadding: const EdgeInsets.symmetric(horizontal: 12),
          childrenPadding: const EdgeInsets.fromLTRB(12, 0, 12, 10),
          dense: true,
          leading: Icon(
            Icons.article_outlined,
            size: 16,
            color: theme.colorScheme.primary,
          ),
          title: Text(
            citation.label,
            style: theme.textTheme.labelMedium?.copyWith(
              color: theme.colorScheme.onSurface,
            ),
          ),
          subtitle: citation.snippet.isEmpty
              ? null
              : Text(
                  citation.snippet,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.labelSmall,
                ),
          children: [
            Align(
              alignment: Alignment.centerLeft,
              child: SelectableText(
                citation.snippet.isEmpty
                    ? 'Bu kaynak için alıntı metni dönmedi.'
                    : citation.snippet,
                style: theme.textTheme.bodySmall?.copyWith(height: 1.5),
              ),
            ),
            if (citation.score > 0)
              Align(
                alignment: Alignment.centerLeft,
                child: Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    'benzerlik: ${citation.score.toStringAsFixed(3)}',
                    style: theme.textTheme.labelSmall,
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}
