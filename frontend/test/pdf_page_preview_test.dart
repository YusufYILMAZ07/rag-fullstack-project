import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';
import 'package:rag_frontend/features/chat/widgets/citation_card.dart';
import 'package:rag_frontend/features/chat/widgets/pdf_page_preview_dialog.dart';
import 'package:rag_frontend/providers/app_providers.dart';

/// 8x8 beyaz PNG: `Image.memory` gerçekten çözülebilsin diye geçerli baytlar.
const String _pngBase64 =
    'iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAD0lEQVR42mP4jwMwDC0JALoev0GJ'
    '6La7AAAAAElFTkSuQmCC';

final Uint8List _pngBytes = base64Decode(_pngBase64);

const Citation _citation = Citation(
  docId: 'doc-1',
  fileName: 'analiz.pdf',
  pageNumber: 4,
  snippet: 'Limit, bir fonksiyonun belli bir noktaya yaklaşırken aldığı değerdir.',
  score: 0.87,
);

/// Ağa çıkmayan sahte istemci: çağrılan (belge, sayfa, alıntı) üçlüsünü kaydeder.
class _FakePreviewApi extends ApiClient {
  _FakePreviewApi({this.failure}) : super(baseUrl: 'http://preview.test');

  final Object? failure;
  final List<({String documentId, int page, String quote})> calls =
      <({String documentId, int page, String quote})>[];

  @override
  Future<Uint8List> fetchPagePreview(
    String documentId,
    int pageNumber, {
    String? quote,
    int dpi = 130,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    calls.add((documentId: documentId, page: pageNumber, quote: quote ?? ''));
    final error = failure;
    if (error != null) {
      throw error;
    }
    return _pngBytes;
  }
}

Future<void> _pumpCitation(
  WidgetTester tester,
  ApiClient api, {
  Citation citation = _citation,
}) async {
  await tester.pumpWidget(
    ProviderScope(
      overrides: [apiClientProvider.overrideWithValue(api)],
      child: MaterialApp(
        home: Scaffold(
          body: Padding(
            padding: const EdgeInsets.all(16),
            child: CitationCard(citation: citation),
          ),
        ),
      ),
    ),
  );
  await tester.pump();
}

/// Diyaloğu açar ve PNG baytlarının çözülmesini bekler.
Future<void> _openPreview(WidgetTester tester) async {
  await tester.tap(find.byType(CitationCard));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

void main() {
  group('ApiClient sayfa önizlemesi', () {
    test('önizleme adresi belge, sayfa, q ve dpi üretir', () {
      final client = ApiClient(baseUrl: 'http://localhost:8000/');
      final uri = client.documentPagePreviewUrl(
        'doc-1',
        4,
        quote: 'Limit tanımı ve türev',
        dpi: 110,
      );
      expect(uri.path, '/api/documents/doc-1/pages/4/preview');
      expect(uri.queryParameters['q'], 'Limit tanımı ve türev');
      expect(uri.queryParameters['dpi'], '110');

      // Alıntı verilmezse `q` hiç gönderilmez: sunucu vurgusuz sayfa üretir.
      final plain = client.documentPagePreviewUrl('doc-2', 1);
      expect(plain.path, '/api/documents/doc-2/pages/1/preview');
      expect(plain.queryParameters.containsKey('q'), isFalse);
      expect(plain.queryParameters['dpi'], '130');
      client.close();
    });

    test('fetchPagePreview PNG baytlarını ister ve döndürür', () async {
      late http.Request captured;
      final client = ApiClient(
        baseUrl: 'http://localhost:8000',
        httpClient: MockClient((request) async {
          captured = request;
          return http.Response.bytes(
            _pngBytes,
            200,
            headers: {'content-type': 'image/png'},
          );
        }),
      );

      final bytes = await client.fetchPagePreview(
        'doc-1',
        3,
        quote: 'Lineer cebir',
      );

      expect(captured.method, 'GET');
      expect(captured.url.path, '/api/documents/doc-1/pages/3/preview');
      expect(captured.url.queryParameters['q'], 'Lineer cebir');
      expect(captured.headers['accept'], 'image/png');
      expect(bytes, _pngBytes);
      client.close();
    });

    test('fetchPagePreview 404 hatasını ApiException\'a çevirir', () async {
      final client = ApiClient(
        baseUrl: 'http://localhost:8000',
        httpClient: MockClient(
          (request) async => http.Response.bytes(
            utf8.encode(
              jsonEncode({
                'error': {
                  'code': 'not_found',
                  'message': 'Belgenin PDF dosyası diskte bulunamadı.',
                },
              }),
            ),
            404,
            headers: {'content-type': 'application/json'},
          ),
        ),
      );

      await expectLater(
        client.fetchPagePreview('yok', 1),
        throwsA(
          isA<ApiException>()
              .having((error) => error.isNotFound, 'isNotFound', true)
              .having(
                (error) => error.message,
                'message',
                contains('bulunamadı'),
              ),
        ),
      );
      client.close();
    });
  });

  group('CitationCard → PdfPagePreviewDialog', () {
    testWidgets('atıf kartına dokununca vurgulu sayfa kanıtı açılır', (
      tester,
    ) async {
      final api = _FakePreviewApi();
      await _pumpCitation(tester, api);

      expect(find.text('[analiz.pdf, s. 4]'), findsOneWidget);
      expect(find.byType(PdfPagePreviewDialog), findsNothing);

      await _openPreview(tester);

      expect(find.byType(PdfPagePreviewDialog), findsOneWidget);
      expect(find.text('analiz.pdf · Sayfa 4'), findsOneWidget);
      expect(find.byKey(const Key('pdf-preview-image')), findsOneWidget);
      // Alıntı diyalogda da gösterilir: vurgunun kaynağı görünür olur.
      // (Kart üzerindeki kısa alıntı + diyalogdaki vurgu şeridi.)
      expect(find.text(_citation.snippet), findsNWidgets(2));
      expect(api.calls, hasLength(1));
      expect(api.calls.single.documentId, 'doc-1');
      expect(api.calls.single.page, 4);
      expect(api.calls.single.quote, _citation.snippet);
    });

    testWidgets('sonraki/önceki sayfa istekleri doğru numarayla atılır', (
      tester,
    ) async {
      final api = _FakePreviewApi();
      await _pumpCitation(tester, api);
      await _openPreview(tester);

      // Atıf 4. sayfadan geldiği için "önceki" etkindir.
      expect(
        tester
            .widget<IconButton>(
              find.widgetWithIcon(IconButton, Icons.chevron_left_rounded),
            )
            .onPressed,
        isNotNull,
      );

      await tester.tap(find.byTooltip('Sonraki sayfa'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.text('analiz.pdf · Sayfa 5'), findsOneWidget);
      expect(api.calls.map((call) => call.page), [4, 5]);

      await tester.tap(find.byTooltip('Önceki sayfa'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.text('analiz.pdf · Sayfa 4'), findsOneWidget);
      // Sayfa önbelleğe alınır: geri dönüşte yeniden indirilmez.
      expect(api.calls.map((call) => call.page), [4, 5]);
    });

    testWidgets('önizleme alınamazsa çevrimdışı uyarısı gösterilir', (
      tester,
    ) async {
      final api = _FakePreviewApi(failure: ApiException.network());
      await _pumpCitation(tester, api);
      await _openPreview(tester);

      expect(find.text('Çevrimdışısın'), findsOneWidget);
      expect(find.textContaining('sunucuda üretilir'), findsOneWidget);
      expect(find.byKey(const Key('pdf-preview-image')), findsNothing);

      await tester.tap(find.text('Yeniden dene'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));

      expect(api.calls, hasLength(2));
      expect(api.calls.last.page, 4);
    });

    testWidgets('1. sayfada "önceki sayfa" pasiftir', (tester) async {
      final api = _FakePreviewApi();
      await _pumpCitation(
        tester,
        api,
        citation: const Citation(
          docId: 'doc-1',
          fileName: 'analiz.pdf',
          pageNumber: 1,
        ),
      );
      await _openPreview(tester);

      expect(find.text('analiz.pdf · Sayfa 1'), findsOneWidget);
      expect(
        tester
            .widget<IconButton>(
              find.widgetWithIcon(IconButton, Icons.chevron_left_rounded),
            )
            .onPressed,
        isNull,
      );
    });

    testWidgets('sayfa bilgisi olmayan atıf diyalog açmaz', (tester) async {
      final api = _FakePreviewApi();
      await _pumpCitation(
        tester,
        api,
        citation: const Citation(docId: 'doc-9', fileName: 'eski.pdf'),
      );

      expect(find.text('[eski.pdf]'), findsOneWidget);
      await tester.tap(find.byType(CitationCard));
      await tester.pump(const Duration(milliseconds: 300));

      expect(find.byType(PdfPagePreviewDialog), findsNothing);
      expect(api.calls, isEmpty);
    });
  });
}
