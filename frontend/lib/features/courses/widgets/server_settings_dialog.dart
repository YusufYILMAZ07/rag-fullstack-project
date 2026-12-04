import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/config/app_config.dart';
import '../../../core/network/api_exception.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';
import '../../../providers/sync_controller.dart';

Future<void> showServerSettingsDialog(BuildContext context) {
  return showDialog<void>(
    context: context,
    builder: (_) => const ServerSettingsDialog(),
  );
}

/// Sunucu adresi + hibrit LLM (bulut/yerel) ayarları.
///
/// Sunucu adresi `SharedPreferences`'a, LLM ayarları backend'de
/// `data/llm_settings.json` dosyasına yazılır. API anahtarı yalnızca
/// gönderilir; sunucu maskeli biçimini döndürür.
class ServerSettingsDialog extends ConsumerStatefulWidget {
  const ServerSettingsDialog({super.key});

  @override
  ConsumerState<ServerSettingsDialog> createState() =>
      _ServerSettingsDialogState();
}

class _ServerSettingsDialogState extends ConsumerState<ServerSettingsDialog> {
  late final TextEditingController _server;
  final TextEditingController _model = TextEditingController();
  final TextEditingController _baseUrl = TextEditingController();
  final TextEditingController _apiKey = TextEditingController();

  LlmSettings? _llm;
  String _mode = 'auto';
  String _provider = '';
  bool _loadingLlm = true;
  bool _saving = false;
  bool _testing = false;
  bool _obscureKey = true;
  String? _llmError;
  String? _saveError;
  LlmTestResult? _test;

  @override
  void initState() {
    super.initState();
    _server = TextEditingController(text: ref.read(settingsProvider).serverUrl);
    _loadLlm();
  }

  @override
  void dispose() {
    _server.dispose();
    _model.dispose();
    _baseUrl.dispose();
    _apiKey.dispose();
    super.dispose();
  }

  Future<void> _loadLlm() async {
    setState(() {
      _loadingLlm = true;
      _llmError = null;
    });
    try {
      ref.invalidate(llmSettingsProvider);
      final settings = await ref.read(llmSettingsProvider.future);
      if (!mounted) {
        return;
      }
      _applySettings(settings);
      setState(() {
        _llm = settings;
        _loadingLlm = false;
      });
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _loadingLlm = false;
        _llmError = error.message;
      });
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _loadingLlm = false;
        _llmError = 'LLM ayarları okunamadı: $error';
      });
    }
  }

  void _applySettings(LlmSettings settings) {
    _mode = settings.llmMode;
    _provider = settings.cloudProvider;
    _model.text = settings.cloudModelOverride;
    _baseUrl.text = settings.cloudBaseUrl;
    _apiKey.clear();
    _test = null;
  }

  List<String> get _providers {
    final available = _llm?.availableProviders ?? const <String>[];
    if (available.isNotEmpty) {
      return available;
    }
    return _provider.isEmpty ? const [] : [_provider];
  }

  String _providerLabel(String provider) => switch (provider) {
    'gemini' => 'Google Gemini',
    'groq' => 'Groq',
    'openai' => 'OpenAI',
    'custom' => 'OpenAI uyumlu (özel)',
    _ => provider,
  };

  String get _modeHint => switch (_mode) {
    'smart' =>
      'Akıllı (Edge–Cloud): kısa soru-cevap internet olsa bile cihazda (Ollama) '
          'çalışır — sıfır maliyet, maksimum gizlilik. Uzun not/Feynman/quiz '
          'sentezi bulut anahtarı varsa buluta gider, hata olursa otomatik '
          'yerele düşer.',
    'auto' =>
      'Hibrit: önce bulut denenir; anahtar yoksa veya bulut hata verirse '
          'soru otomatik olarak yerel Ollama modeline düşer.',
    'cloud' => 'Yalnızca bulut: anahtar/bağlantı yoksa istek hata verir.',
    _ =>
      'Yerel: tüm üretim Ollama üzerinde çalışır; internet gerekmez, '
          'veri cihazdan çıkmaz.',
  };

  /// Formdaki bulut alanlarını backend'e yazar; anahtar boşsa korunur.
  Future<LlmSettings> _persistLlm() async {
    final settings = await ref
        .read(apiClientProvider)
        .updateLlmSettings(
          llmMode: _mode,
          cloudProvider: _provider.isEmpty ? null : _provider,
          cloudApiKey: _apiKey.text.trim().isEmpty ? null : _apiKey.text.trim(),
          cloudModel: _model.text.trim(),
          cloudBaseUrl: _baseUrl.text.trim(),
        );
    _apiKey.clear();
    if (mounted) {
      setState(() => _llm = settings);
    }
    ref.invalidate(llmSettingsProvider);
    ref.invalidate(healthProvider);
    return settings;
  }

  Future<void> _save() async {
    final serverValue = _server.text.trim();
    if (serverValue.isEmpty) {
      setState(() => _saveError = 'Sunucu adresi boş olamaz.');
      return;
    }
    if (_llm != null && _provider == 'custom' && _baseUrl.text.trim().isEmpty) {
      setState(
        () => _saveError =
            'Özel sağlayıcı için OpenAI uyumlu bir Base URL girin.',
      );
      return;
    }
    setState(() {
      _saving = true;
      _saveError = null;
    });
    try {
      if (_llm != null) {
        await _persistLlm();
      }
      final normalized = AppConfig.normalize(serverValue);
      await ref.read(settingsProvider.notifier).setServerUrl(normalized);
      await ref.read(syncControllerProvider.notifier).refresh();
      if (!mounted) {
        return;
      }
      setState(() => _saving = false);
      Navigator.of(context).pop();
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            _llm == null
                ? 'Sunucu adresi $normalized olarak kaydedildi.'
                : 'Sunucu ve AI motoru ayarları kaydedildi.',
          ),
        ),
      );
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _saving = false;
        _saveError = error.message;
      });
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _saving = false;
        _saveError = 'Ayarlar kaydedilemedi: $error';
      });
    }
  }

  /// Önce form değerlerini kaydeder, sonra sağlayıcının `/models` ucunu
  /// sorgular. Böylece test, ekranda görünen ayarlarla yapılmış olur.
  Future<void> _testConnection() async {
    if (_testing || _saving || _llm == null) {
      return;
    }
    setState(() {
      _testing = true;
      _test = null;
      _saveError = null;
    });
    try {
      await _persistLlm();
      final result = await ref.read(apiClientProvider).testCloudLlm();
      if (!mounted) {
        return;
      }
      setState(() => _test = result);
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      setState(
        () => _test = LlmTestResult(
          ok: false,
          provider: _provider,
          model: _model.text.trim(),
          mode: _mode,
          detail: error.message,
        ),
      );
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(
        () => _test = LlmTestResult(
          ok: false,
          provider: _provider,
          model: _model.text.trim(),
          mode: _mode,
          detail: 'Bağlantı testi çalıştırılamadı: $error',
        ),
      );
    } finally {
      if (mounted) {
        setState(() => _testing = false);
      }
    }
  }

  Future<void> _resetServer() async {
    setState(() => _saving = true);
    await ref.read(settingsProvider.notifier).resetServerUrl();
    _server.text = ref.read(settingsProvider).serverUrl;
    await ref.read(syncControllerProvider.notifier).refresh();
    if (!mounted) {
      return;
    }
    setState(() => _saving = false);
  }

  Future<void> _resetLlm() async {
    setState(() {
      _saving = true;
      _saveError = null;
    });
    try {
      await ref.read(apiClientProvider).resetLlmSettings();
      ref.invalidate(llmSettingsProvider);
      ref.invalidate(healthProvider);
      final settings = await ref.read(llmSettingsProvider.future);
      if (!mounted) {
        return;
      }
      _applySettings(settings);
      setState(() {
        _llm = settings;
        _saving = false;
      });
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('LLM ayarları ortam değişkenlerine sıfırlandı.'),
        ),
      );
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _saving = false;
        _saveError = error.message;
      });
    } on Object catch (error) {
      if (!mounted) {
        return;
      }
      setState(() {
        _saving = false;
        _saveError = 'LLM ayarları sıfırlanamadı: $error';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final busy = _saving || _testing;
    return AlertDialog(
      title: const Text('Sunucu ve AI Motoru'),
      content: SizedBox(
        width: 540,
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(context).height * 0.66,
          ),
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _sectionTitle(
                  theme,
                  Icons.dns_outlined,
                  'Sunucu Bağlantısı',
                  'Backend adresi (ör. http://127.0.0.1:8000). Android '
                      'emülatöründe http://10.0.2.2:8000 kullanın.',
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: _server,
                  enabled: !busy,
                  keyboardType: TextInputType.url,
                  autocorrect: false,
                  decoration: const InputDecoration(
                    labelText: 'Sunucu adresi',
                    prefixIcon: Icon(Icons.dns_outlined),
                  ),
                  onSubmitted: (_) => _save(),
                ),
                const SizedBox(height: 6),
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        'Platform varsayılanı: ${AppConfig.defaultBaseUrl}',
                        style: theme.textTheme.labelSmall,
                      ),
                    ),
                    TextButton(
                      onPressed: busy ? null : _resetServer,
                      child: const Text('Yerel varsayılan'),
                    ),
                  ],
                ),
                const Divider(height: 28),
                _sectionTitle(
                  theme,
                  Icons.hub_outlined,
                  'AI Motoru',
                  'Akıllı mod karmaşıklığa göre yönlendirir: kısa işler cihazda, '
                      'uzun sentez bulutta. Hibrit mod ise bulutu dener, '
                      'başarısız olursa yerel modele düşer. Anahtar yalnızca '
                      'sunucuda saklanır ve maskeli gösterilir.',
                ),
                const SizedBox(height: 12),
                if (_loadingLlm)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 18),
                    child: Center(
                      child: SizedBox.square(
                        dimension: 22,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      ),
                    ),
                  )
                else if (_llmError != null)
                  _ErrorBox(
                    message: _llmError!,
                    action: TextButton.icon(
                      onPressed: _loadLlm,
                      icon: const Icon(Icons.refresh_rounded, size: 18),
                      label: const Text('Tekrar dene'),
                    ),
                  )
                else
                  _buildLlmSection(theme, busy),
                if (_saveError != null) ...[
                  const SizedBox(height: 12),
                  _ErrorBox(message: _saveError!),
                ],
              ],
            ),
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: busy ? null : () => Navigator.of(context).pop(),
          child: const Text('Vazgeç'),
        ),
        FilledButton(
          onPressed: busy ? null : _save,
          child: _saving
              ? const SizedBox.square(
                  dimension: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('Kaydet'),
        ),
      ],
    );
  }

  Widget _buildLlmSection(ThemeData theme, bool busy) {
    final llm = _llm!;
    final defaultModel = llm.defaultModelFor(_provider);
    final locked = llm.envLocked.isNotEmpty;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SegmentedButton<String>(
          segments: const [
            ButtonSegment(
              value: 'smart',
              label: Text('Akıllı'),
              icon: Icon(Icons.bolt_rounded, size: 16),
            ),
            ButtonSegment(
              value: 'auto',
              label: Text('Hibrit'),
              icon: Icon(Icons.auto_mode_rounded, size: 16),
            ),
            ButtonSegment(
              value: 'cloud',
              label: Text('Bulut'),
              icon: Icon(Icons.cloud_outlined, size: 16),
            ),
            ButtonSegment(
              value: 'offline',
              label: Text('Yerel'),
              icon: Icon(Icons.memory_rounded, size: 16),
            ),
          ],
          selected: {_mode},
          onSelectionChanged: busy
              ? null
              : (selection) {
                  setState(() {
                    _mode = selection.first;
                    _test = null;
                  });
                },
        ),
        const SizedBox(height: 8),
        Text(_modeHint, style: theme.textTheme.labelSmall),
        if (locked) ...[
          const SizedBox(height: 6),
          Text(
            'Ortam değişkeniyle önceden ayarlı: ${llm.envLocked.join(', ')}. '
            'Kaydettiğiniz değerler bunları geçersiz kılar.',
            style: theme.textTheme.labelSmall?.copyWith(
              color: theme.colorScheme.tertiary,
            ),
          ),
        ],
        const SizedBox(height: 14),
        DropdownButtonFormField<String>(
          key: ValueKey('llm-provider-$_provider'),
          initialValue: _providers.contains(_provider) ? _provider : null,
          decoration: const InputDecoration(
            labelText: 'Bulut sağlayıcısı',
            prefixIcon: Icon(Icons.cloud_queue_rounded),
          ),
          items: [
            for (final provider in _providers)
              DropdownMenuItem(
                value: provider,
                child: Text(_providerLabel(provider)),
              ),
          ],
          onChanged: busy
              ? null
              : (value) {
                  if (value == null) {
                    return;
                  }
                  setState(() {
                    _provider = value;
                    _model.clear();
                    if (value != 'custom') {
                      _baseUrl.clear();
                    }
                    _test = null;
                  });
                },
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _model,
          enabled: !busy,
          autocorrect: false,
          decoration: InputDecoration(
            labelText: 'Model',
            hintText: defaultModel.isEmpty
                ? 'Sağlayıcı varsayılanı'
                : defaultModel,
            prefixIcon: const Icon(Icons.tune_rounded),
            helperText: defaultModel.isEmpty
                ? 'Boş bırakılırsa sağlayıcının varsayılan modeli kullanılır.'
                : 'Boş bırakılırsa: $defaultModel',
          ),
        ),

        const SizedBox(height: 12),
        TextField(
          controller: _baseUrl,
          enabled: !busy,
          keyboardType: TextInputType.url,
          autocorrect: false,
          decoration: const InputDecoration(
            labelText: 'Base URL (isteğe bağlı)',
            hintText: 'https://api.openai.com/v1',
            prefixIcon: Icon(Icons.link_rounded),
            helperText:
                'Yalnızca özel/OpenAI uyumlu uçlar için; boşsa sağlayıcı '
                'varsayılanı kullanılır.',
          ),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _apiKey,
          enabled: !busy,
          obscureText: _obscureKey,
          autocorrect: false,
          enableSuggestions: false,
          decoration: InputDecoration(
            labelText: 'API anahtarı',
            hintText: llm.cloudKeySet
                ? 'Kayıtlı anahtar: ${llm.cloudApiKeyMasked}'
                : 'Anahtar kayıtlı değil',
            prefixIcon: const Icon(Icons.key_outlined),
            helperText:
                'Boş bırakılırsa mevcut anahtar korunur. Anahtar hiçbir '
                'zaman tam olarak geri dönmez.',
            suffixIcon: IconButton(
              tooltip: _obscureKey ? 'Anahtarı göster' : 'Anahtarı gizle',
              onPressed: () => setState(() => _obscureKey = !_obscureKey),
              icon: Icon(
                _obscureKey
                    ? Icons.visibility_outlined
                    : Icons.visibility_off_outlined,
              ),
            ),
          ),
        ),
        const SizedBox(height: 8),
        Text(
          llm.cloudConfigured
              ? 'Bulut yapılandırıldı · ${llm.cloudModel}'
              : 'Bulut yapılandırılmadı',
          style: theme.textTheme.labelSmall?.copyWith(
            color: llm.cloudConfigured
                ? theme.colorScheme.primary
                : theme.colorScheme.outline,
          ),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: [
            TextButton.icon(
              onPressed: busy ? null : _resetLlm,
              icon: const Icon(Icons.restart_alt_rounded, size: 18),
              label: const Text('LLM sıfırla'),
            ),
            OutlinedButton.icon(
              onPressed: busy ? null : _testConnection,
              icon: _testing
                  ? const SizedBox.square(
                      dimension: 14,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.network_check_rounded, size: 18),
              label: const Text('Bağlantıyı test et'),
            ),
          ],
        ),

        if (_test != null) ...[
          const SizedBox(height: 10),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: _test!.ok
                  ? theme.colorScheme.primaryContainer.withValues(alpha: 0.5)
                  : theme.colorScheme.errorContainer.withValues(alpha: 0.45),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(
                  _test!.ok
                      ? Icons.check_circle_outline_rounded
                      : Icons.error_outline_rounded,
                  size: 18,
                  color: _test!.ok
                      ? theme.colorScheme.primary
                      : theme.colorScheme.error,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _test!.ok ? 'Bağlantı başarılı' : 'Bağlantı başarısız',
                        style: theme.textTheme.labelMedium?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      if (_test!.detail.isNotEmpty)
                        Text(_test!.detail, style: theme.textTheme.labelSmall),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _sectionTitle(
    ThemeData theme,
    IconData icon,
    String title,
    String subtitle,
  ) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(icon, size: 18, color: theme.colorScheme.primary),
        const SizedBox(width: 8),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: theme.textTheme.titleSmall),
              const SizedBox(height: 2),
              Text(subtitle, style: theme.textTheme.labelSmall),
            ],
          ),
        ),
      ],
    );
  }
}

class _ErrorBox extends StatelessWidget {
  const _ErrorBox({required this.message, this.action});

  final String message;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: theme.colorScheme.errorContainer.withValues(alpha: 0.4),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        children: [
          Icon(
            Icons.error_outline_rounded,
            size: 18,
            color: theme.colorScheme.onErrorContainer,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              message,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onErrorContainer,
              ),
            ),
          ),
          ?action,
        ],
      ),
    );
  }
}
