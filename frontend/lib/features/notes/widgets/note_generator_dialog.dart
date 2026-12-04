import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_exception.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../common/widgets/engine_badge.dart';

Future<bool?> showNoteGeneratorDialog(
  BuildContext context, {
  required String courseId,
}) => showDialog<bool>(
  context: context,
  barrierDismissible: false,
  builder: (_) => NoteGeneratorDialog(courseId: courseId),
);

/// Map-Reduce not üretimi: format/odak seçimi + SSE aşama göstergesi +
/// canlı Markdown önizlemesi.
class NoteGeneratorDialog extends ConsumerStatefulWidget {
  const NoteGeneratorDialog({super.key, required this.courseId});

  final String courseId;

  @override
  ConsumerState<NoteGeneratorDialog> createState() =>
      _NoteGeneratorDialogState();
}

class _NoteGeneratorDialogState extends ConsumerState<NoteGeneratorDialog> {
  final TextEditingController _title = TextEditingController();

  /// Opsiyonel sayfa aralığı (1 tabanlı). Boş bırakılırsa tüm sayfalar işlenir.
  final TextEditingController _pageStart = TextEditingController();
  final TextEditingController _pageEnd = TextEditingController();

  /// Canlı SSE önizlemesi ayrı bir `ValueNotifier`'da tutulur: her token tüm
  /// diyaloğu değil yalnızca `ValueListenableBuilder` ile önizleme alanını
  /// yeniden çizer (yüzlerce token'da kare düşmesini engeller).
  final ValueNotifier<String> _buffer = ValueNotifier<String>('');
  String _format = NoteFormats.detailed;
  String _focus = NoteFocuses.concepts;
  bool _save = true;
  bool _generating = false;
  bool _done = false;
  bool _stopped = false;
  String? _error;
  String _stageLabel = '';
  double _progress = 0;
  String _engine = '';
  String _engineProvider = '';
  String _engineModel = '';
  bool _fallbackUsed = false;
  String _fallbackReason = '';

  /// Opsiyonel kaynak daraltması; boşsa dersin tüm hazır PDF'leri kullanılır.
  final Set<String> _selectedDocuments = <String>{};
  StreamSubscription<NoteStreamEvent>? _subscription;

  @override
  void dispose() {
    _subscription?.cancel();
    _title.dispose();
    _pageStart.dispose();
    _pageEnd.dispose();
    _buffer.dispose();
    super.dispose();
  }

  /// Sayfa alanlarını doğrular; hata varsa kullanıcıya gösterilecek metni döner.
  String? _pageRangeError() {
    final rawStart = _pageStart.text.trim();
    final rawEnd = _pageEnd.text.trim();
    if (rawStart.isEmpty && rawEnd.isEmpty) {
      return null;
    }
    final start = rawStart.isEmpty ? null : int.tryParse(rawStart);
    final end = rawEnd.isEmpty ? null : int.tryParse(rawEnd);
    if ((rawStart.isNotEmpty && start == null) ||
        (rawEnd.isNotEmpty && end == null)) {
      return 'Sayfa numaraları yalnızca rakam olmalı.';
    }
    if ((start != null && start < 1) || (end != null && end < 1)) {
      return 'Sayfa numarası 1 veya daha büyük olmalı.';
    }
    if (start != null && end != null && end < start) {
      return 'Bitiş sayfası başlangıçtan küçük olamaz.';
    }
    return null;
  }

  void _start() {
    final rangeError = _pageRangeError();
    if (rangeError != null) {
      setState(() {
        _error = rangeError;
        _generating = false;
      });
      return;
    }
    final start = int.tryParse(_pageStart.text.trim());
    final end = int.tryParse(_pageEnd.text.trim());
    setState(() {
      _generating = true;
      _done = false;
      _stopped = false;
      _buffer.value = '';
      _error = null;
      _stageLabel = 'Hazırlanıyor…';
      _progress = 0;
      _engine = '';
      _engineProvider = '';
      _engineModel = '';
      _fallbackUsed = false;
      _fallbackReason = '';
    });
    final request = NoteStreamRequest(
      courseId: widget.courseId,
      format: _format,
      focus: _focus,
      title: _title.text.trim().isEmpty ? null : _title.text.trim(),
      documentIds: _selectedDocuments.isEmpty
          ? null
          : _selectedDocuments.toList(growable: false),
      save: _save,
      pageStart: start,
      pageEnd: end,
    );
    _subscription = ref
        .read(noteRepositoryProvider)
        .generateStream(request)
        .listen(
          _onEvent,
          onError: (Object error) {
            if (!mounted) {
              return;
            }
            setState(() {
              _generating = false;
              _stageLabel = 'Üretim başarısız';
              _error = error is ApiException
                  ? error.message
                  : 'Ders notu üretilemedi: $error';
            });
          },
          onDone: () {
            if (!mounted) {
              return;
            }
            setState(() {
              _generating = false;
              // Akış `done` olayı gelmeden kapandıysa başarı gösterme: eskiden
              // yeşil tik çiziliyor, kullanıcı notun kaydedildiğini sanıyordu.
              if (!_done && !_stopped && _error == null) {
                _stageLabel = 'Akış kesildi';
                _error =
                    'Bağlantı tamamlanma bilgisi gelmeden kapandı; not '
                    'kaydedilmedi. Sunucu günlüğünü kontrol edip yeniden deneyin.';
              }
            });
          },
        );
  }

  void _onEvent(NoteStreamEvent event) {
    if (!mounted) {
      return;
    }
    switch (event) {
      case final NoteStageEvent stage:
        setState(() {
          _stageLabel = stage.displayLabel;
          _progress = stage.progress;
          // Motor bilgisi ilk aşamadan itibaren gelir: rozet "%5"te görünür.
          if (stage.engine.isNotEmpty) {
            _engine = stage.engine;
            _engineProvider = stage.provider;
            _engineModel = stage.model;
            _fallbackUsed = stage.fallbackUsed;
            _fallbackReason = stage.fallbackReason;
          }
        });
      case final NoteTokenEvent token:
        // Yalnızca ValueListenableBuilder abonesi yeniden çizilir.
        _buffer.value += token.text;
      case final NoteDoneEvent done:
        setState(() {
          _generating = false;
          _done = true;
          _progress = 1;
          _stageLabel = 'Tamamlandı';
          // `done` motor alanlarını boş gönderirse aşama olaylarından gelen
          // rozet bilgisi korunur.
          if (done.engine.isNotEmpty) {
            _engine = done.engine;
            _engineProvider = done.provider;
            _engineModel = done.model;
            _fallbackUsed = done.fallbackUsed;
            _fallbackReason = done.fallbackReason;
          }
          // Canlı akış ham model metnidir; sunucu başlık/kaynak ekleyerek
          // sonlandırdığı için kaydedilen nihai Markdown'ı göster.
          final finalMarkdown = done.note?.markdown;
          if (finalMarkdown != null && finalMarkdown.isNotEmpty) {
            _buffer.value = finalMarkdown;
          }
        });
        ref.invalidate(notesProvider(widget.courseId));
        _subscription?.cancel();
        _subscription = null;
      case final NoteErrorEvent error:
        setState(() {
          _generating = false;
          _error = error.message;
        });
        _subscription?.cancel();
        _subscription = null;
    }
  }

  /// Kullanıcı akışı yarıda keser: abonelik iptal edilir, kısmi önizleme kalır.
  void _stop() {
    _subscription?.cancel();
    _subscription = null;
    if (!mounted) {
      return;
    }
    setState(() {
      _generating = false;
      _stopped = true;
      _stageLabel = 'Durduruldu';
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final size = MediaQuery.sizeOf(context);
    final showPreview =
        _generating ||
        _done ||
        _stopped ||
        _error != null ||
        _buffer.value.isNotEmpty;

    return Dialog(
      insetPadding: const EdgeInsets.all(24),
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxWidth: 820,
          maxHeight: size.height * 0.9,
          minWidth: size.width < 520 ? size.width - 40 : 520,
        ),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 18, 20, 12),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Icon(
                    Icons.auto_awesome_outlined,
                    color: theme.colorScheme.primary,
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      'Ders Notu Üret',
                      style: theme.textTheme.headlineSmall,
                    ),
                  ),
                  IconButton(
                    tooltip: 'Kapat',
                    onPressed: _generating
                        ? null
                        : () => Navigator.of(context).pop(_done),
                    icon: const Icon(Icons.close_rounded),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              if (!showPreview)
                Flexible(
                  child: SingleChildScrollView(child: _buildForm(theme)),
                ),
              if (showPreview) ...[
                Row(
                  children: [
                    if (_generating)
                      const SizedBox.square(
                        dimension: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    else if (_stopped)
                      Icon(
                        Icons.stop_circle_outlined,
                        size: 18,
                        color: theme.colorScheme.outline,
                      )
                    else if (_error != null)
                      Icon(
                        Icons.error_outline_rounded,
                        size: 18,
                        color: theme.colorScheme.error,
                      )
                    else
                      Icon(
                        Icons.check_circle_rounded,
                        size: 18,
                        color: theme.colorScheme.primary,
                      ),
                    const SizedBox(width: 8),
                    // Dar pencerede uzun model/fallback etiketi taşmasın:
                    // aşama metni ve rozet alt satıra sarılır.
                    Expanded(
                      child: Wrap(
                        spacing: 8,
                        runSpacing: 4,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          Text(_stageLabel, style: theme.textTheme.labelLarge),
                          if (_engine.isNotEmpty)
                            EngineBadge(
                              engine: _engine,
                              provider: _engineProvider,
                              model: _engineModel,
                              fallbackUsed: _fallbackUsed,
                            ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      '${(_progress * 100).round()}%',
                      style: theme.textTheme.labelSmall,
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(value: _progress),
                ),
                if (_fallbackUsed) ...[
                  const SizedBox(height: 10),
                  EngineFallbackNotice(reason: _fallbackReason),
                ],
                if (_error != null) ...[
                  const SizedBox(height: 10),
                  _ErrorBox(message: _error!),
                ],
                const SizedBox(height: 12),
                Flexible(child: _previewContent(theme)),
                const SizedBox(height: 10),
                Row(
                  children: [
                    if (_done)
                      Expanded(
                        child: Text(
                          'Not kaydedildi ve listeye eklendi.',
                          style: theme.textTheme.labelSmall,
                        ),
                      )
                    else if (_stopped)
                      Expanded(
                        child: Text(
                          'Üretim durduruldu; kısmi önizleme kaydedilmedi.',
                          style: theme.textTheme.labelSmall,
                        ),
                      ),
                    const Spacer(),
                    if (_generating)
                      TextButton.icon(
                        onPressed: _stop,
                        icon: const Icon(Icons.stop_rounded, size: 18),
                        label: const Text('Durdur'),
                      )
                    else ...[
                      if (_stopped || _error != null)
                        TextButton.icon(
                          onPressed: _start,
                          icon: const Icon(Icons.refresh_rounded, size: 18),
                          label: const Text('Yeniden Üret'),
                        ),
                      const SizedBox(width: 8),
                      FilledButton(
                        onPressed: () => Navigator.of(context).pop(_done),
                        child: const Text('Tamam'),
                      ),
                    ],
                  ],
                ),
              ],
              if (!showPreview) ...[
                const SizedBox(height: 8),
                Row(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    TextButton(
                      onPressed: () => Navigator.of(context).pop(false),
                      child: const Text('Vazgeç'),
                    ),
                    const SizedBox(width: 8),
                    FilledButton.icon(
                      onPressed: _start,
                      icon: const Icon(Icons.play_arrow_rounded, size: 18),
                      label: const Text('Üret'),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _previewContent(ThemeData theme) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: theme.colorScheme.outlineVariant),
      ),
      child: ValueListenableBuilder<String>(
        valueListenable: _buffer,
        builder: (context, markdown, _) => SingleChildScrollView(
          child: markdown.trim().isEmpty
              ? Text(
                  _generating
                      ? 'Kaynaklar taranıyor, not hazırlanıyor…'
                      : 'İçerik boş döndü.',
                  style: theme.textTheme.bodySmall,
                )
              : MarkdownBody(
                  data: markdown,
                  selectable: true,
                  styleSheet: MarkdownStyleSheet(
                    p: theme.textTheme.bodyMedium,
                    h1: theme.textTheme.headlineMedium,
                    h2: theme.textTheme.headlineSmall,
                    h3: theme.textTheme.titleLarge,
                  ),
                ),
        ),
      ),
    );
  }

  Widget _buildForm(ThemeData theme) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'Kaynak: dersin indekslenmiş PDF\'leri (Map-Reduce ile bölümlenir).',
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 10),
        _buildDocumentSelector(theme),
        const SizedBox(height: 14),
        DropdownButtonFormField<String>(
          initialValue: _format,
          decoration: const InputDecoration(labelText: 'Format'),
          items: [
            for (final format in NoteFormats.values)
              DropdownMenuItem(
                value: format,
                child: Text(NoteFormats.label(format)),
              ),
          ],
          onChanged: (value) {
            if (value != null) {
              setState(() => _format = value);
            }
          },
        ),
        const SizedBox(height: 6),
        Text(
          NoteFormats.description(_format),
          style: theme.textTheme.labelSmall,
        ),
        const SizedBox(height: 14),
        DropdownButtonFormField<String>(
          initialValue: _focus,
          decoration: const InputDecoration(labelText: 'Odak'),
          items: [
            for (final focus in NoteFocuses.values)
              DropdownMenuItem(
                value: focus,
                child: Text(NoteFocuses.label(focus)),
              ),
          ],
          onChanged: (value) {
            if (value != null) {
              setState(() => _focus = value);
            }
          },
        ),
        const SizedBox(height: 14),
        TextField(
          controller: _title,
          decoration: const InputDecoration(
            labelText: 'Başlık (isteğe bağlı)',
            hintText: 'Boş bırakılırsa ders adından üretilir',
          ),
        ),
        const SizedBox(height: 14),
        _buildPageRange(theme),
        const SizedBox(height: 6),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          value: _save,
          onChanged: (value) => setState(() => _save = value),
          title: const Text('Üretilen notu kaydet'),
          subtitle: const Text(
            'Kapatırsanız yalnızca önizleme gösterilir, listeye eklenmez.',
          ),
        ),
      ],
    );
  }

  /// Opsiyonel sayfa aralığı alanları.
  ///
  /// Dev kitaplarda (400+ sayfa) çevrimdışı üretim tüm belgeyi özetlemeye
  /// çalışıp zaman aşımına uğrayabiliyordu; aralık verilerek yalnızca istenen
  /// bölüm işlenir. Boş bırakılırsa sunucu tüm sayfaları kullanır.
  Widget _buildPageRange(ThemeData theme) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Sayfa Aralığı (Başlangıç – Bitiş)', style: theme.textTheme.labelLarge),
        const SizedBox(height: 6),
        Row(
          children: [
            Expanded(
              child: TextField(
                key: const Key('note-page-start'),
                controller: _pageStart,
                enabled: !_generating,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'Başlangıç',
                  hintText: 'örn. 12',
                  prefixIcon: Icon(Icons.first_page_rounded),
                ),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: TextField(
                key: const Key('note-page-end'),
                controller: _pageEnd,
                enabled: !_generating,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'Bitiş',
                  hintText: 'örn. 48',
                  prefixIcon: Icon(Icons.last_page_rounded),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 4),
        Text(
          'Boş bırakılırsa tüm sayfalar kullanılır. Çevrimdışı modda uzun '
          'kitaplarda aralık seçmek zaman aşımını önler.',
          style: theme.textTheme.labelSmall,
        ),
      ],
    );
  }

  /// Hazır PDF'ler arasından kaynak seçimi.
  ///
  /// Seçim yapılmazsa sunucu dersin tüm indeksli PDF'lerinden not üretir; tek
  /// PDF varsa seçici hiç gösterilmez.
  Widget _buildDocumentSelector(ThemeData theme) {
    final documents = ref.watch(documentsProvider(widget.courseId)).valueOrNull;
    final ready = (documents ?? const <PdfDocument>[])
        .where((document) => document.isReady)
        .toList(growable: false);
    if (ready.length < 2) {
      return const SizedBox.shrink();
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'Kaynak PDF seçimi (isteğe bağlı)',
          style: theme.textTheme.labelLarge,
        ),
        const SizedBox(height: 4),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: [
            for (final document in ready)
              FilterChip(
                label: Text(
                  document.fileName,
                  overflow: TextOverflow.ellipsis,
                ),
                selected: _selectedDocuments.contains(document.id),
                onSelected: (selected) => setState(() {
                  if (selected) {
                    _selectedDocuments.add(document.id);
                  } else {
                    _selectedDocuments.remove(document.id);
                  }
                }),
              ),
          ],
        ),
        const SizedBox(height: 4),
        Text(
          _selectedDocuments.isEmpty
              ? 'Seçim yoksa dersin tüm hazır PDF\'leri kullanılır.'
              : '${_selectedDocuments.length} PDF seçildi.',
          style: theme.textTheme.labelSmall,
        ),
      ],
    );
  }
}

class _ErrorBox extends StatelessWidget {
  const _ErrorBox({required this.message});

  final String message;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: scheme.errorContainer.withValues(alpha: 0.35),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Text(
        message,
        style: Theme.of(
          context,
        ).textTheme.bodySmall?.copyWith(color: scheme.onErrorContainer),
      ),
    );
  }
}
