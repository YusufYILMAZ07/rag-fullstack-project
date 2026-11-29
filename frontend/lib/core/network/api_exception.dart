import 'dart:convert';

/// Backend'in standart hata zarfını taşıyan istemci hatası.
///
/// Sunucu `{"error": {"code": "...", "message": "...", "details": {...}}}`
/// döner; ağ kopmalarında `isNetworkError` true olur ve arayüz çevrimdışı
/// moda geçer.
class ApiException implements Exception {
  const ApiException(
    this.message, {
    this.statusCode,
    this.code,
    this.details,
    this.isNetworkError = false,
  });

  factory ApiException.network([String? message]) => ApiException(
    message ?? 'Sunucuya ulaşılamıyor. Yerel önbellek kullanılıyor.',
    isNetworkError: true,
  );

  /// HTTP yanıt gövdesini (varsa hata zarfını) ayrıştırır.
  factory ApiException.fromHttp(int statusCode, String body) {
    String? code;
    var message = '';
    Map<String, dynamic>? details;
    try {
      final decoded = jsonDecode(body);
      if (decoded is Map<String, dynamic>) {
        final error = decoded['error'];
        if (error is Map<String, dynamic>) {
          code = error['code']?.toString();
          message = (error['message'] ?? '').toString();
          final rawDetails = error['details'];
          if (rawDetails is Map<String, dynamic>) {
            details = rawDetails;
          }
        } else if (decoded['detail'] != null) {
          message = decoded['detail'].toString();
        }
      }
    } on FormatException {
      // Gövde JSON değil; aşağıdaki durum koduna göre mesaj üretilir.
    }
    if (message.isEmpty) {
      message = _fallbackMessage(statusCode);
    }
    return ApiException(
      message,
      statusCode: statusCode,
      code: code,
      details: details,
    );
  }

  final String message;
  final int? statusCode;
  final String? code;
  final Map<String, dynamic>? details;
  final bool isNetworkError;

  bool get isNotFound => statusCode == 404;
  bool get isConflict => statusCode == 409;
  bool get isUnauthorized => statusCode == 401 || statusCode == 403;

  /// 409'da hangi dosyanın mükerrer olduğunu (varsa) döndürür.
  String? get conflictFileName {
    final value = details?['file_name'] ?? details?['file'];
    return value?.toString();
  }

  static String _fallbackMessage(int statusCode) => switch (statusCode) {
    400 => 'İstek geçersiz.',
    401 || 403 => 'Bu işlem için yetkiniz yok.',
    404 => 'İstenen kayıt bulunamadı.',
    409 => 'Bu kayıt zaten mevcut.',
    413 => 'Dosya boyutu sınırı aşıldı.',
    422 => 'Gönderilen veriler doğrulanamadı.',
    429 => 'Çok fazla istek gönderildi; biraz bekleyin.',
    >= 500 => 'Sunucu geçici bir hata verdi; daha sonra tekrar deneyin.',
    _ => 'Beklenmeyen bir hata oluştu.',
  };

  @override
  String toString() =>
      'ApiException(${statusCode ?? 'ağ'}, ${code ?? '-'}): $message';
}
