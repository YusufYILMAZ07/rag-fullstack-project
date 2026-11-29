import 'package:flutter/foundation.dart';

/// Backend adresi arayüzden değil, `.env` dosyasından gelir.
///
/// Değer derleme sırasında `--dart-define-from-file=.env` ile gömülür:
///   flutter run --dart-define-from-file=.env
class AppConfig {
  const AppConfig._();

  static const String _envBaseUrl = String.fromEnvironment('API_BASE_URL');

  /// `.env` verilmediğinde uygulamanın tamamen çalışmaz hale gelmemesi için
  /// platforma uygun makul bir varsayılana düşüyoruz.
  static String get baseUrl {
    final configured = _envBaseUrl.trim();
    if (configured.isNotEmpty) {
      return _stripTrailingSlash(configured);
    }

    if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) {
      return 'http://10.0.2.2:8000';
    }

    return 'http://localhost:8000';
  }

  static String _stripTrailingSlash(String url) {
    var normalized = url;
    while (normalized.length > 1 && normalized.endsWith('/')) {
      normalized = normalized.substring(0, normalized.length - 1);
    }
    return normalized;
  }

  static Uri endpoint(String path, [Map<String, String>? query]) {
    final uri = Uri.parse('$baseUrl$path');
    if (query == null || query.isEmpty) {
      return uri;
    }
    return uri.replace(queryParameters: query);
  }
}
