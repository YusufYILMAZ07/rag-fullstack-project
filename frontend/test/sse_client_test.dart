import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/core/network/sse_client.dart';

void main() {
  group('SseParser', () {
    test('event + data çerçevesini ayrıştırır', () {
      final parser = SseParser();
      final events = parser.feed('event: token\ndata: {"text":"merhaba"}\n\n');

      expect(events, hasLength(1));
      expect(events.single.event, 'token');
      expect(events.single.json?['text'], 'merhaba');
    });

    test('`: ping` heartbeat ve yorum satırlarını yok sayar', () {
      final parser = SseParser();

      expect(parser.feed(': ping\n\n'), isEmpty);

      final events = parser.feed(': ping\ndata: yasak\n\n');
      expect(events, hasLength(1));
      expect(events.single.event, 'message');
      expect(events.single.data, 'yasak');
    });

    test('çok satırlı data alanlarını \\n ile birleştirir', () {
      final parser = SseParser();
      final events = parser.feed('data: bir\ndata: iki\n\n');

      expect(events.single.data, 'bir\niki');
    });

    test('keyfi parça sınırlarında olayı tamamlar', () {
      final parser = SseParser();
      const chunks = ['ev', 'ent: tok', 'en\ndata: {"text":"a', 'b"}\n', '\n'];

      final events = <SseEvent>[];
      for (final chunk in chunks) {
        events.addAll(parser.feed(chunk));
      }

      expect(events, hasLength(1));
      expect(events.single.event, 'token');
      expect(events.single.json?['text'], 'ab');
    });

    test('CRLF satır sonlarını destekler', () {
      final parser = SseParser();
      final events = parser.feed('event: done\r\ndata: {}\r\n\r\n');

      expect(events, hasLength(1));
      expect(events.single.event, 'done');
      expect(events.single.data, '{}');
    });

    test('birden çok olayı sırayla yayınlar', () {
      final parser = SseParser();
      final events = parser.feed('data: 1\n\ndata: 2\n\n');

      expect(events.map((event) => event.data), ['1', '2']);
    });

    test('bozuk JSON gövdesinde json null döner', () {
      final parser = SseParser();
      final events = parser.feed('data: {bozuk\n\n');

      expect(events.single.json, isNull);
    });

    test('flush() tampondaki yarım kalan olayı kaybetmeden yayınlar', () {
      final parser = SseParser();

      expect(parser.feed('event: done\ndata: {"ok":true}'), isEmpty);

      final events = parser.flush();
      expect(events, hasLength(1));
      expect(events.single.event, 'done');
      expect(events.single.json?['ok'], true);
    });

    test('flush() çok satırlı data tamponunu tek olayda birleştirir', () {
      final parser = SseParser();

      parser.feed('data: bir\ndata: iki');
      final events = parser.flush();

      expect(events, hasLength(1));
      expect(events.single.data, 'bir\niki');
    });

    test('flush() boş tamponda olay üretmez', () {
      final parser = SseParser();
      parser.feed('data: tamam\n\n');

      expect(parser.flush(), isEmpty);
    });
  });

  group('SseClient', () {
    test('parçalı akışı olaylara çevirir ve heartbeat\'i atlar', () async {
      final chunks = [
        utf8.encode('event: meta\ndata: {"model":"qwen2.5:3b"}\n\n'),
        utf8.encode(': ping\n\n'),
        utf8.encode('event: token\ndata: {"text":"Mer'),
        utf8.encode('haba"}\n\n'),
      ];
      final client = MockClient.streaming(
        (request, bodyStream) async => http.StreamedResponse(
          Stream<List<int>>.fromIterable(chunks),
          200,
          headers: {'content-type': 'text/event-stream'},
        ),
      );
      final sse = SseClient(httpClient: client);

      final events = await sse
          .connect(
            uri: Uri.parse('http://test.local/api/chat/ask/stream'),
            method: 'POST',
            body: {'question': 'Türev nedir?'},
          )
          .toList();

      expect(events.map((event) => event.event), ['meta', 'token']);
      expect(events.first.json?['model'], 'qwen2.5:3b');
      expect(events.last.json?['text'], 'Merhaba');
      sse.close();
    });

    test('HTTP hata zarfını ApiException olarak fırlatır', () async {
      final client = MockClient(
        (request) async => http.Response(
          jsonEncode({
            'error': {
              'code': 'not_found',
              'message': 'Belge bulunamadı.',
              'details': {'document_id': 'yok'},
            },
          }),
          404,
          headers: {'content-type': 'application/json'},
        ),
      );
      final sse = SseClient(httpClient: client);

      await expectLater(
        sse.connect(
          uri: Uri.parse('http://test.local/api/documents/yok/status'),
        ),
        emitsError(
          isA<ApiException>()
              .having((error) => error.statusCode, 'statusCode', 404)
              .having((error) => error.code, 'code', 'not_found')
              .having((error) => error.message, 'message', 'Belge bulunamadı.'),
        ),
      );
      sse.close();
    });

    test('abonelik iptal edilince yeni olaylar yayınlanmaz', () async {
      final controller = StreamController<List<int>>();
      final client = MockClient.streaming(
        (request, bodyStream) async =>
            http.StreamedResponse(controller.stream, 200),
      );
      final sse = SseClient(httpClient: client);
      final events = <SseEvent>[];

      final subscription = sse
          .connect(uri: Uri.parse('http://test.local/stream'))
          .listen(events.add);

      controller.add(utf8.encode('data: ilk\n\n'));
      await Future<void>.delayed(const Duration(milliseconds: 30));
      expect(events, hasLength(1));

      unawaited(subscription.cancel());
      controller.add(utf8.encode('data: ikinci\n\n'));
      await Future<void>.delayed(const Duration(milliseconds: 50));

      expect(events, hasLength(1));

      await controller.close();
      sse.close();
    });
    test(
      'akış ortasında ağ kopmasını ApiException.network olarak sarar',
      () async {
        final controller = StreamController<List<int>>();
        final client = MockClient.streaming(
          (request, bodyStream) async =>
              http.StreamedResponse(controller.stream, 200),
        );
        final sse = SseClient(httpClient: client);
        final events = <SseEvent>[];
        Object? failure;
        final finished = Completer<void>();

        sse
            .connect(uri: Uri.parse('http://test.local/stream'))
            .listen(
              events.add,
              onError: (Object error) {
                failure = error;
                if (!finished.isCompleted) {
                  finished.complete();
                }
              },
              onDone: () {
                if (!finished.isCompleted) {
                  finished.complete();
                }
              },
            );

        controller.add(utf8.encode('data: ilk\n\n'));
        await Future<void>.delayed(const Duration(milliseconds: 20));
        controller.addError(http.ClientException('Bağlantı koptu'));
        await finished.future.timeout(const Duration(seconds: 2));

        expect(events, hasLength(1));
        expect(failure, isA<ApiException>());
        final error = failure! as ApiException;
        expect(error.isNetworkError, isTrue);
        expect(error.message, contains('koptu'));

        await controller.close();
        sse.close();
      },
    );

    test('close() dışarıdan verilen istemciyi kapatmaz', () async {
      var requests = 0;
      final client = MockClient((request) async {
        requests += 1;
        return http.Response('data: {}\n\n', 200);
      });
      final sse = SseClient(httpClient: client)..close();

      // `close()` sonrası yeni bağlantı reddedilir ama dış istemci hâlâ
      // kullanılabilir olmalı (sahibi çağırandır).
      await expectLater(
        sse.connect(uri: Uri.parse('http://test.local/stream')).toList(),
        throwsA(isA<ApiException>()),
      );
      expect(
        (await client.get(Uri.parse('http://test.local/ping'))).statusCode,
        200,
      );
      expect(requests, 1);
    });
  });
}
