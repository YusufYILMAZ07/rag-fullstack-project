import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';

/// `/api/settings/llm` için tipik sunucu yanıtı.
Map<String, Object?> _settingsPayload({String mode = 'auto'}) => {
  'llm_mode': mode,
  'cloud_provider': 'gemini',
  'cloud_model': 'gemini-2.0-flash',
  'cloud_model_override': '',
  'cloud_base_url': 'https://generativelanguage.googleapis.com',
  'cloud_configured': true,
  'cloud_key_set': true,
  'cloud_api_key_masked': 'AIza…7f2c',
  'cloud_timeout_seconds': 45,
  'offline_model': 'qwen2.5:3b',
  'available_providers': ['gemini', 'groq', 'openai', 'custom'],
  'default_models': {
    'gemini': 'gemini-2.0-flash',
    'groq': 'llama-3.3-70b-versatile',
  },
  'env_locked': ['cloud_api_key'],
  'settings_file': 'data/llm_settings.json',
};

void main() {
  group('LlmSettings', () {
    test('maskeli anahtar ve sağlayıcı varsayılanlarını çözümler', () {
      final settings = LlmSettings.fromJson(_settingsPayload());

      expect(settings.llmMode, 'auto');
      expect(settings.isHybrid, isTrue);
      expect(settings.modeLabel, 'Hibrit');
      expect(settings.cloudProvider, 'gemini');
      expect(settings.cloudModel, 'gemini-2.0-flash');
      expect(settings.cloudKeySet, isTrue);
      expect(settings.cloudApiKeyMasked, 'AIza…7f2c');
      expect(settings.cloudTimeoutSeconds, 45);
      expect(settings.offlineModel, 'qwen2.5:3b');
      expect(settings.availableProviders, contains('groq'));
      expect(settings.defaultModelFor('gemini'), 'gemini-2.0-flash');
      expect(settings.defaultModelFor('bilinmeyen'), '');
      expect(settings.isEnvLocked('cloud_api_key'), isTrue);
      expect(settings.isEnvLocked('llm_mode'), isFalse);
    });

    test('eksik alanlarda güvenli varsayılanlara döner', () {
      final settings = LlmSettings.fromJson(const {});

      expect(settings.llmMode, 'auto');
      expect(settings.cloudProvider, '');
      expect(settings.cloudKeySet, isFalse);
      expect(settings.cloudTimeoutSeconds, 60);
      expect(settings.availableProviders, isEmpty);
      expect(settings.defaultModels, isEmpty);
    });
  });

  group('HealthStatus motor bilgisi', () {
    test('llm bileşenindeki engine/provider alanlarını önceliklendirir', () {
      final health = HealthStatus.fromJson({
        'status': 'ok',
        'models': {'llm': 'gemini-2.0-flash'},
        'components': [
          {
            'name': 'llm',
            'state': 'ok',
            'extra': {
              'engine': 'cloud',
              'provider': 'gemini',
              'model': 'gemini-2.0-flash',
            },
          },
        ],
        'settings': {'llm_mode': 'auto', 'cloud_enabled': true},
      });

      expect(health.engine, 'cloud');
      expect(health.engineModel, 'gemini-2.0-flash');
      expect(health.provider, 'gemini');
      expect(health.llmMode, 'auto');
      expect(health.llmModeLabel, 'Hibrit');
      expect(health.autoFallback, isFalse);
    });

    test('fallback_used bayrağı yerel modele düşüldüğünü bildirir', () {
      final health = HealthStatus.fromJson({
        'status': 'degraded',
        'components': [
          {
            'name': 'llm',
            'state': 'degraded',
            'extra': {
              'engine': 'offline',
              'fallback_used': true,
              'fallback_reason': 'timeout',
            },
          },
        ],
        'settings': {'llm_mode': 'auto', 'cloud_enabled': true},
      });

      expect(health.engine, 'offline');
      expect(health.autoFallback, isTrue);
    });
  });

  group('SSE motor olayları', () {
    test('meta olayı bulut etkinse bulut motorunu bildirir', () {
      final meta = ChatMetaEvent.fromJson({
        'model': 'gemini-2.0-flash',
        'session_id': 's1',
        'retrieved_chunks': 4,
        'llm_mode': 'auto',
        'cloud': true,
      });

      expect(meta.engine, 'cloud');
      expect(meta.retrievedChunks, 4);
      expect(meta.sessionId, 's1');
    });

    test('meta olayı offline modda yerel motoru bildirir', () {
      final meta = ChatMetaEvent.fromJson({
        'model': 'qwen2.5:3b',
        'llm_mode': 'offline',
        'cloud': false,
      });

      expect(meta.engine, 'offline');
    });

    test('done olayı fallback nedenini taşır', () {
      final done = ChatDoneEvent.fromJson({
        'session_id': 's1',
        'engine': 'offline',
        'provider': 'gemini',
        'fallback_used': true,
        'fallback_reason': 'bağlantı zaman aşımı',
      });

      expect(done.engine, 'offline');
      expect(done.provider, 'gemini');
      expect(done.fallbackUsed, isTrue);
      expect(done.fallbackReason, 'bağlantı zaman aşımı');
    });

    test('not done olayı motor alanlarını çözümler', () {
      final done = NoteDoneEvent.fromJson({
        'title': 'Türev Notu',
        'char_count': 1200,
        'model': 'qwen2.5:3b',
        'engine': 'offline',
        'provider': '',
        'fallback_used': true,
        'fallback_reason': 'kota',
      });

      expect(done.engine, 'offline');
      expect(done.fallbackUsed, isTrue);
      expect(done.fallbackReason, 'kota');
      expect(done.title, 'Türev Notu');
    });
  });

  group('ApiClient LLM ayarları', () {
    ApiClient buildClient(
      List<http.Request> requests,
      Future<http.Response> Function(http.Request request) handler,
    ) => ApiClient(
      baseUrl: 'http://localhost:8000',
      httpClient: MockClient((request) {
        requests.add(request);
        return handler(request);
      }),
    );

    test('GET /api/settings/llm maskeli ayarları döndürür', () async {
      final requests = <http.Request>[];
      final client = buildClient(
        requests,
        (_) async => http.Response(
          jsonEncode(_settingsPayload()),
          200,
          headers: {'content-type': 'application/json'},
        ),
      );
      addTearDown(client.close);

      final settings = await client.getLlmSettings();

      expect(requests.single.method, 'GET');
      expect(requests.single.url.path, '/api/settings/llm');
      expect(settings.cloudProvider, 'gemini');
      expect(settings.cloudKeySet, isTrue);
    });

    test('PUT yalnızca verilen alanları gönderir', () async {
      final requests = <http.Request>[];
      final client = buildClient(
        requests,
        (_) async => http.Response(
          jsonEncode(_settingsPayload(mode: 'cloud')),
          200,
          headers: {'content-type': 'application/json'},
        ),
      );
      addTearDown(client.close);

      final settings = await client.updateLlmSettings(
        llmMode: 'cloud',
        cloudModel: 'gemini-2.0-flash',
        cloudApiKey: 'gizli-anahtar',
      );

      final request = requests.single;
      expect(request.method, 'PUT');
      expect(request.url.path, '/api/settings/llm');
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      expect(body, {
        'llm_mode': 'cloud',
        'cloud_model': 'gemini-2.0-flash',
        'cloud_api_key': 'gizli-anahtar',
      });
      // Yanıt gövdesi yalnızca maskeli anahtarı taşır.
      expect(settings.cloudApiKeyMasked, isNot('gizli-anahtar'));
    });

    test('boş/verilmeyen alanlar gövdeye eklenmez', () async {
      final requests = <http.Request>[];
      final client = buildClient(
        requests,
        (_) async => http.Response(
          jsonEncode(_settingsPayload()),
          200,
          headers: {'content-type': 'application/json'},
        ),
      );
      addTearDown(client.close);

      await client.updateLlmSettings(llmMode: 'auto');

      final body = jsonDecode(requests.single.body) as Map<String, dynamic>;
      expect(body, {'llm_mode': 'auto'});
      expect(body.containsKey('cloud_api_key'), isFalse);
    });

    test('DELETE ve POST /test uçları doğru yöntemleri kullanır', () async {
      final requests = <http.Request>[];
      final client = buildClient(requests, (request) async {
        if (request.method == 'DELETE') {
          return http.Response(
            jsonEncode({'detail': 'sıfırlandı'}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response(
          jsonEncode({
            'ok': true,
            'provider': 'gemini',
            'model': 'gemini-2.0-flash',
            'mode': 'auto',
            'detail': 'erişilebilir',
            'models': ['gemini-2.0-flash'],
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      });
      addTearDown(client.close);

      await client.resetLlmSettings();
      final result = await client.testCloudLlm();

      expect(requests.map((request) => request.method), ['DELETE', 'POST']);
      expect(requests.last.url.path, '/api/settings/llm/test');
      expect(result.ok, isTrue);
      expect(result.models, contains('gemini-2.0-flash'));
    });
  });
}
