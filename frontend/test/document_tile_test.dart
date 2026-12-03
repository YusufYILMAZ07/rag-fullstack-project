import 'dart:async';

import 'package:drift/native.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/date_symbol_data_local.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/data/local/app_database.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';
import 'package:rag_frontend/data/repositories/document_repository.dart';
import 'package:rag_frontend/features/documents/widgets/document_tile.dart';
import 'package:rag_frontend/providers/app_providers.dart';

class _FakeDocumentRepository extends DocumentRepository {
  _FakeDocumentRepository(AppDatabase db)
    : super(
        db: db,
        api: ApiClient(baseUrl: 'http://test.invalid'),
      );

  final StreamController<DocumentProgress> _progress =
      StreamController<DocumentProgress>.broadcast();
  int monitorCalls = 0;
  int refreshCalls = 0;

  @override
  Stream<DocumentProgress> monitor(String documentId) {
    monitorCalls++;
    return _progress.stream;
  }

  @override
  Future<void> refresh(String courseId) async {
    refreshCalls++;
  }

  void emit(DocumentProgress progress) => _progress.add(progress);

  void emitError(Object error) => _progress.addError(error);

  Future<void> close() => _progress.close();
}

void main() {
  setUpAll(() async {
    await initializeDateFormatting('tr_TR');
  });

  Future<_FakeDocumentRepository> pumpTile(
    WidgetTester tester,
    PdfDocument document,
  ) async {
    tester.view.physicalSize = const Size(1000, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final database = AppDatabase(NativeDatabase.memory());
    final repository = _FakeDocumentRepository(database);
    addTearDown(database.close);
    addTearDown(repository.close);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [documentRepositoryProvider.overrideWithValue(repository)],
        child: MaterialApp(
          home: Scaffold(body: DocumentTile(document: document)),
        ),
      ),
    );
    await tester.pump();
    return repository;
  }

  PdfDocument processingDocument() => PdfDocument(
    id: 'd1',
    courseId: 'c1',
    fileName: 'analiz.pdf',
    status: DocumentStatuses.indexing,
    createdAt: DateTime(2026, 2, 1),
  );

  testWidgets('canlı ilerleme yüzdesini ve aşama mesajını gösterir', (
    tester,
  ) async {
    final repository = await pumpTile(tester, processingDocument());

    repository.emit(
      const DocumentProgress(
        documentId: 'd1',
        status: DocumentStatuses.indexing,
        stage: 'embedding',
        message: 'Sayfa 3/7 işlendi',
        progress: 0.42,
      ),
    );
    await tester.pump();
    await tester.pump();

    expect(find.text('Vektörler hesaplanıyor'), findsOneWidget);
    expect(find.text('42%'), findsOneWidget);
    expect(find.text('Sayfa 3/7 işlendi'), findsOneWidget);
  });

  testWidgets('terminal olaydan sonra sunucu verisi yeniden çekilir', (
    tester,
  ) async {
    final repository = await pumpTile(tester, processingDocument());

    repository.emit(
      const DocumentProgress(
        documentId: 'd1',
        status: DocumentStatuses.ready,
        stage: 'done',
        progress: 1,
      ),
    );
    await tester.pump();
    await tester.pump();

    expect(repository.refreshCalls, 1);
    expect(find.text('Hazır'), findsOneWidget);
  });

  testWidgets('terminal olay tekrar gelse de yenileme bir kez çalışır', (
    tester,
  ) async {
    final repository = await pumpTile(tester, processingDocument());
    const done = DocumentProgress(
      documentId: 'd1',
      status: DocumentStatuses.ready,
      stage: 'done',
      progress: 1,
    );

    repository.emit(done);
    await tester.pump();
    await tester.pump();
    repository.emit(done);
    await tester.pump();
    await tester.pump();

    expect(repository.refreshCalls, 1);
  });

  testWidgets('akış hatasında mesaj ve tekrar dene düğmesi gösterilir', (
    tester,
  ) async {
    final repository = await pumpTile(tester, processingDocument());

    repository.emitError(ApiException.network());
    await tester.pump();
    await tester.pump();

    expect(find.text('Tekrar dene'), findsOneWidget);
    expect(find.textContaining('Sunucuya ulaşılamıyor'), findsOneWidget);

    await tester.tap(find.text('Tekrar dene'));
    await tester.pump();
    await tester.pump();

    expect(repository.refreshCalls, 1);
    expect(repository.monitorCalls, greaterThanOrEqualTo(2));
  });

  testWidgets('başarısız belge sunucu hata mesajını gösterir', (tester) async {
    final document = PdfDocument(
      id: 'd2',
      courseId: 'c1',
      fileName: 'bozuk.pdf',
      status: DocumentStatuses.failed,
      createdAt: DateTime(2026, 2, 1),
      errorMessage: 'PDF metni çıkarılamadı.',
    );

    await pumpTile(tester, document);

    expect(find.text('Başarısız'), findsOneWidget);
    expect(find.text('PDF metni çıkarılamadı.'), findsOneWidget);
    expect(find.byType(LinearProgressIndicator), findsNothing);
  });
}
