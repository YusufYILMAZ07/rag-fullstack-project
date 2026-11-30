import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import 'api_exception.dart';

/// Tek bir SSE olayı (`event:` + birleştirilmiş `data:` satırları).
class SseEvent {
  const SseEvent({required this.event, required this.data, this.id});

  final String event;
  final String data;
  final String? id;

  bool get hasData => data.isNotEmpty;

  /// `data:` gövdesini JSON olarak çözmeye çalışır; bozuksa `null`.
  Map<String, dynamic>? get json {
    if (!hasData) {
      return null;
    }
    try {
      final decoded = jsonDecode(data);
      return decoded is Map<String, dynamic> ? decoded : null;
    } on FormatException {
      return null;
    }
  }

  @override
  String toString() => 'SseEvent($event, ${data.length} karakter)';
}

/// `text/event-stream` çerçevesini satır satır ayrıştıran saf Dart sınıfı.
///
/// Kurallar (WHATWG SSE):
/// * `event: <ad>` olay adını belirler (varsayılan `message`)
/// * `data: <metin>` birikir; çok satırlı veri `\n` ile birleştirilir
/// * `:` ile başlayan satırlar yorumdur → backend'in `: ping` heartbeat'i yok sayılır
/// * boş satır olayı yayınlar
/// * `\r\n` ve `\n` satır sonları desteklenir; parçalar keyfi sınırlarda bölünebilir
class SseParser {
  String _event = 'message';
  String? _id;
  final List<String> _data = [];
  final StringBuffer _buffer = StringBuffer();

  /// Gelen ham parçayı işler ve tamamlanan olayları döndürür.
  List<SseEvent> feed(String chunk) {
    if (chunk.isEmpty) {
      return const [];
    }
    _buffer.write(chunk);
    final pending = _buffer.toString();
    _buffer.clear();

    final events = <SseEvent>[];
    var start = 0;
    while (true) {
      final newline = pending.indexOf('\n', start);
      if (newline == -1) {
        break;
      }
      var line = pending.substring(start, newline);
      if (line.endsWith('\r')) {
        line = line.substring(0, line.length - 1);
      }
      events.addAll(acceptLine(line));
      start = newline + 1;
    }
    if (start < pending.length) {
      _buffer.write(pending.substring(start));
    }
    return events;
  }

  /// Tek satırı işler (testlerde doğrudan kullanılabilir).
  List<SseEvent> acceptLine(String line) {
    if (line.isEmpty) {
      return _dispatch();
    }
    if (line.startsWith(':')) {
      // Yorum / heartbeat (`: ping`).
      return const [];
    }
    final colon = line.indexOf(':');
    final field = colon == -1 ? line : line.substring(0, colon);
    var value = colon == -1 ? '' : line.substring(colon + 1);
    if (value.startsWith(' ')) {
      value = value.substring(1);
    }
    switch (field) {
      case 'event':
        _event = value.isEmpty ? 'message' : value;
      case 'data':
        _data.add(value);
      case 'id':
        _id = value;
      case 'retry':
        break;
    }
    return const [];
  }

  /// Akış bittiğinde tamponda kalan son olayı (varsa) yayınlar.
  ///
  /// Satırlar işlenirken üretilen olaylar **kaybolmadan** sonuca eklenir;
  /// böylece son `\n\n` çerçevesi gelmeden kapanan akışlarda da tampon boşaltılır.
  List<SseEvent> flush() {
    final events = <SseEvent>[];
    if (_buffer.isNotEmpty) {
      final rest = _buffer.toString();
      _buffer.clear();
      for (final line in const LineSplitter().convert(rest)) {
        events.addAll(acceptLine(line));
      }
    }
    events.addAll(_dispatch());
    return events;
  }

  List<SseEvent> _dispatch() {
    if (_data.isEmpty && _event == 'message' && _id == null) {
      return const [];
    }
    if (_data.isEmpty) {
      _event = 'message';
      _id = null;
      return const [];
    }
    final event = SseEvent(event: _event, data: _data.join('\n'), id: _id);
    _event = 'message';
    _id = null;
    _data.clear();
    return [event];
  }
}

/// Backend `backend/app/core/sse.py` sözleşmesine uygun SSE istemcisi.
///
/// `POST`/`GET` ile akış açar, `event:`/`data:` olaylarını [SseEvent] olarak
/// yayınlar. Dinleyici aboneliği iptal ettiğinde (veya [close] çağrıldığında)
/// alttaki HTTP bağlantısı da temiz biçimde kapatılır. Dışarıdan verilen
/// `http.Client` istemcinin sahibi olmadığı için [close] onu kapatmaz.
class SseClient {
  SseClient({http.Client? httpClient})
    : _http = httpClient ?? http.Client(),
      _ownsClient = httpClient == null;

  /// Hata gövdesini okurken sonsuza kadar beklemeyi önleyen üst sınır.
  static const Duration _errorBodyTimeout = Duration(seconds: 10);

  final http.Client _http;

  /// Dışarıdan istemci verildiyse sahibi çağırandır; [close] onu kapatmaz.
  final bool _ownsClient;
  bool _closed = false;

  Stream<SseEvent> connect({
    required Uri uri,
    String method = 'GET',
    Map<String, String>? headers,
    Object? body,
    Duration connectTimeout = const Duration(seconds: 20),
    Duration idleTimeout = const Duration(seconds: 60),
  }) async* {
    if (_closed) {
      throw ApiException.network('SSE istemcisi kapatıldı.');
    }
    final request = http.Request(method, uri)
      ..headers.addAll({
        'accept': 'text/event-stream',
        'cache-control': 'no-cache',
        ...?headers,
      });
    if (body != null) {
      request.headers['content-type'] = 'application/json; charset=utf-8';
      request.body = jsonEncode(body);
    }

    final response = await _open(request, connectTimeout);

    if (response.statusCode >= 400) {
      throw ApiException.fromHttp(
        response.statusCode,
        await _readErrorBody(response),
      );
    }

    final parser = SseParser();
    // HTTP akışını kendi denetimimizde tutuyoruz: dinleyici iptal edilirse
    // `finally` aboneliği kapatır, soket ve denetleyici boşta kalmaz.
    final chunks = StreamController<String>(sync: true);
    final subscription = response.stream
        .transform(utf8.decoder)
        .timeout(idleTimeout)
        .listen(
          chunks.add,
          onError: chunks.addError,
          onDone: chunks.close,
          cancelOnError: true,
        );
    try {
      await for (final chunk in chunks.stream) {
        if (_closed) {
          return;
        }
        for (final event in parser.feed(chunk)) {
          if (event.hasData) {
            yield event;
          }
        }
      }
    } on TimeoutException {
      throw ApiException.network(
        'Akış ${idleTimeout.inSeconds} saniye boyunca veri göndermedi.',
      );
    } on http.ClientException catch (error) {
      throw ApiException.network(
        'Akış sırasında bağlantı koptu: ${error.message}',
      );
    } on SocketException catch (error) {
      throw ApiException.network(
        'Akış sırasında bağlantı koptu: ${error.message}',
      );
    } finally {
      await subscription.cancel();
      if (!chunks.isClosed) {
        unawaited(chunks.close());
      }
    }

    for (final event in parser.flush()) {
      if (event.hasData) {
        yield event;
      }
    }
  }

  /// İsteği gönderir; bağlantı/timeout hatalarını [ApiException]'a çevirir.
  Future<http.StreamedResponse> _open(
    http.Request request,
    Duration connectTimeout,
  ) async {
    try {
      return await _http.send(request).timeout(connectTimeout);
    } on TimeoutException {
      throw ApiException.network('Sunucu akışı zaman aşımına uğradı.');
    } on http.ClientException catch (error) {
      throw ApiException.network('Sunucuya bağlanılamadı: ${error.message}');
    } on SocketException catch (error) {
      throw ApiException.network('Sunucuya bağlanılamadı: ${error.message}');
    }
  }

  /// 4xx/5xx gövdesini sınırlı süreyle okur (hata zarfı için).
  Future<String> _readErrorBody(http.StreamedResponse response) async {
    try {
      return await response.stream.bytesToString().timeout(_errorBodyTimeout);
    } on TimeoutException {
      return '';
    } on Object {
      return '';
    }
  }

  /// Akış istemcisini kalıcı olarak kapatır (uygulama kapanırken).
  ///
  /// Dışarıdan verilen istemci paylaşıldığı için yalnızca bizim oluşturduğumuz
  /// `http.Client` kapatılır.
  void close() {
    if (_closed) {
      return;
    }
    _closed = true;
    if (_ownsClient) {
      _http.close();
    }
  }
}
