import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

/// Sunucu adresi ve tema tercihinin tek kaynağı.
///
/// Öncelik sırası:
/// 1. `--dart-define=API_BASE_URL=...` (derleme zamanı)
/// 2. Ayarlar ekranından kaydedilen adres (`SharedPreferences`)
/// 3. Platforma uygun varsayılan: Android emülatörü `10.0.2.2`, diğerleri
///    (macOS/iOS/masaüstü) `127.0.0.1`.
class AppConfig {
  const AppConfig._();

  /// Derleme sırasında gömülen adres (`flutter run --dart-define=API_BASE_URL=...`).
  static const String buildBaseUrl = String.fromEnvironment('API_BASE_URL');

  static const String desktopDefaultBaseUrl = 'http://127.0.0.1:8000';
  static const String androidDefaultBaseUrl = 'http://10.0.2.2:8000';

  static const String serverUrlKey = 'server_base_url';
  static const String themeModeKey = 'theme_mode';

  /// `SharedPreferences`'ta değer yokken kullanılan platform varsayılanı.
  static String get defaultBaseUrl {
    final configured = buildBaseUrl.trim();
    if (configured.isNotEmpty) {
      return normalize(configured);
    }
    if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) {
      return androidDefaultBaseUrl;
    }
    return desktopDefaultBaseUrl;
  }

  /// Baştaki/sondaki boşlukları ve sondaki `/` karakterlerini temizler,
  /// şema yoksa `http://` ekler. Boş girdi varsayılana döner.
  static String normalize(String raw) {
    var value = raw.trim();
    if (value.isEmpty) {
      return defaultBaseUrl;
    }
    if (!value.startsWith('http://') && !value.startsWith('https://')) {
      value = 'http://$value';
    }
    while (value.length > 1 && value.endsWith('/')) {
      value = value.substring(0, value.length - 1);
    }
    return Uri.tryParse(value)?.toString() ?? defaultBaseUrl;
  }

  /// Kullanıcıya gösterilen kısa adres (şema olmadan).
  static String displayUrl(String baseUrl) =>
      baseUrl.replaceFirst(RegExp(r'^https?://'), '');

  static String themeModeName(ThemeMode mode) => switch (mode) {
    ThemeMode.light => 'light',
    ThemeMode.dark => 'dark',
    ThemeMode.system => 'system',
  };

  static ThemeMode themeModeFromName(String? name) => switch (name) {
    'light' => ThemeMode.light,
    'dark' => ThemeMode.dark,
    _ => ThemeMode.system,
  };
}
