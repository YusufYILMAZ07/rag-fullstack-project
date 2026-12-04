import 'dart:async';

import 'package:drift/native.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:rag_frontend/data/local/app_database.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';
import 'package:rag_frontend/data/repositories/document_repository.dart';
import 'package:rag_frontend/data/repositories/note_repository.dart';
import 'package:rag_frontend/features/notes/widgets/note_generator_dialog.dart';
import 'package:rag_frontend/providers/app_providers.dart';

/// Ağa çıkmadan, testin elle yaydığı olayları aktaran sahte not deposu.
///
/// `finish()` **await edilmez**: kapanış `done` olayı, dinleyici hâlâ bağlıyken
/// sahte zamanda (fake_async) kuyruğa girer; await edilirse test teardown'ı
/// sonsuza kadar bekler.
class _FakeNoteRepository extends NoteRepository {
  _FakeNoteRepository(AppDatabase db)
    : super(db: db, api: ApiClient(baseUrl: 'http://test.invalid'));

  final StreamController<NoteStreamEvent> _events =
      StreamController<NoteStreamEvent>();
  NoteStreamRequest? lastRequest;

  @override
  Stream<NoteStreamEvent> generateStream(NoteStreamRequest request) {
    lastRequest = request;
    return _events.stream;
  }

  void emit(NoteStreamEvent event) => _events.add(event);

  void finish() => unawaited(_events.close());
}

/// `documentsProvider` gerçek `drift` izleme akışına bağlanmasın diye sahte:
/// widget testi sonunda kapanan sorgu akışı sahte zamanda bekleyen bir
/// `Timer` bırakıyor ve "A Timer is still pending" hatası veriyordu.
class _FakeDocumentRepository extends DocumentRepository {
  _FakeDocumentRepository(AppDatabase db, this.documents)
    : super(db: db, api: ApiClient(baseUrl: 'http://test.invalid'));

  final List<PdfDocument> documents;

  @override
  Stream<List<PdfDocument>> watchDocuments(String courseId) =>
      Stream<List<PdfDocument>>.value(documents);
}

/// Sunucunun artık her aşama olayıyla gönderdiği motor bilgisi.
const _stageNote = NoteStageEvent(
  stage: 'mapping',
  message: 'A.pdf (s. 1–12) özetleniyor',
  progress: 0.05,
  index: 1,
  total: 4,
  engine: 'offline',
  provider: 'ollama',
  model: 'qwen2.5:3b',
);

PdfDocument _document(String id, String fileName) => PdfDocument(
  id: id,
  courseId: 'course-1',
  fileName: fileName,
  status: DocumentStatuses.ready,
  createdAt: DateTime(2026, 1, 1),
);


Future<_FakeNoteRepository> _pumpDialog(
  WidgetTester tester, {
  List<PdfDocument> documents = const <PdfDocument>[],
}) async {
  final db = AppDatabase(NativeDatabase.memory());
  addTearDown(db.close);
  final repository = _FakeNoteRepository(db);
  addTearDown(repository.finish);
  final documentRepository = _FakeDocumentRepository(db, documents);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        databaseProvider.overrideWithValue(db),
        apiClientProvider.overrideWithValue(
          ApiClient(baseUrl: 'http://test.invalid'),
        ),
        noteRepositoryProvider.overrideWithValue(repository),
        documentRepositoryProvider.overrideWithValue(documentRepository),
      ],
      child: const MaterialApp(
        home: Scaffold(body: NoteGeneratorDialog(courseId: 'course-1')),
      ),
    ),
  );
  await tester.pump(); // abonelikler kurulur
  await tester.pump(); // akış değerleri çizilir
  return repository;
}

Future<void> _startGeneration(WidgetTester tester) async {
  await tester.tap(find.widgetWithText(FilledButton, 'Üret'));
  await tester.pump();
}

void main() {
  group('NoteStageEvent', () {
    test('motor bilgisini ve ayrıntılı mesajı çözümler', () {
      const message = 'Uzun bölüm 1/2 sıkıştırılıyor (parti 1/2)';
      final event = NoteStageEvent.fromJson(const {
        'stage': 'condense',
        'message': message,
        'progress': 0.08,
        'engine': 'offline',
        'provider': 'ollama',
        'model': 'qwen2.5:3b',
        'fallback_used': true,
        'fallback_reason': 'zaman aşımı',
      });

      expect(event.stage, 'condense');
      expect(event.progress, 0.08);
      expect(event.engine, 'offline');
      expect(event.model, 'qwen2.5:3b');
      expect(event.fallbackUsed, isTrue);
      expect(event.displayLabel, message);
    });

    test('mesaj yoksa aşama adına düşer', () {
      final event = NoteStageEvent.fromJson(const {'stage': 'reducing'});

      expect(event.engine, isEmpty);
      expect(event.fallbackUsed, isFalse);
      expect(event.displayLabel, 'Not birleştiriliyor');
    });
  });

  testWidgets('aşama metni ve motor rozeti ilk yüzdede görünür', (
    tester,
  ) async {
    final repository = await _pumpDialog(tester);
    await _startGeneration(tester);

    repository
      ..emit(_stageNote)
      ..emit(const NoteTokenEvent('# Ders Notu'));
    await tester.pump();

    expect(find.text('A.pdf (s. 1–12) özetleniyor'), findsOneWidget);
    expect(find.text('Yerel · qwen2.5:3b'), findsOneWidget);
    expect(find.text('5%'), findsOneWidget);
  });

  testWidgets('akış done olayı gelmeden kapanırsa hata gösterir', (
    tester,
  ) async {
    final repository = await _pumpDialog(tester);
    await _startGeneration(tester);

    repository
      ..emit(_stageNote)
      ..emit(const NoteTokenEvent('# Ders Notu'));
    await tester.pump();

    // Sunucu `done` olayı göndermeden bağlantıyı kapatır.
    repository.finish();
    await tester.pump();

    expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);
    expect(find.byIcon(Icons.check_circle_rounded), findsNothing);
    expect(find.text('Akış kesildi'), findsOneWidget);
    expect(find.textContaining('tamamlanma bilgisi gelmeden'), findsOneWidget);
    expect(find.widgetWithText(TextButton, 'Yeniden Üret'), findsOneWidget);
  });

  testWidgets('done olayı sonrası başarı durumu ve rozet korunur', (
    tester,
  ) async {
    final repository = await _pumpDialog(tester);
    await _startGeneration(tester);

    repository
      ..emit(_stageNote)
      ..emit(const NoteTokenEvent('canlı metin'))
      ..emit(
        const NoteDoneEvent(
          title: 'Türev',
          charCount: 120,
          model: 'qwen2.5:3b',
          engine: 'offline',
          provider: 'ollama',
        ),
      );
    await tester.pump();

    expect(find.byIcon(Icons.check_circle_rounded), findsOneWidget);
    expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
    expect(find.text('Tamamlandı'), findsOneWidget);
    expect(find.text('Not kaydedildi ve listeye eklendi.'), findsOneWidget);
    expect(find.text('Yerel · qwen2.5:3b'), findsOneWidget);
  });

  testWidgets('istek seçilen format ve odakla gönderilir', (tester) async {
    final repository = await _pumpDialog(tester);
    await _startGeneration(tester);

    repository.emit(
      const NoteDoneEvent(title: 'Türev', charCount: 10, model: 'qwen2.5:3b'),
    );
    await tester.pump();

    final request = repository.lastRequest;
    expect(request, isNotNull);
    expect(request!.courseId, 'course-1');
    expect(request.format, NoteFormats.detailed);
    expect(request.focus, NoteFocuses.concepts);
    expect(request.documentIds, isNull);
    expect(request.save, isTrue);
  });

  testWidgets('hazır PDF seçimi isteğe document_ids ekler', (tester) async {
    final repository = await _pumpDialog(
      tester,
      documents: [_document('doc-a', 'A.pdf'), _document('doc-b', 'B.pdf')],
    );

    await tester.tap(find.widgetWithText(FilterChip, 'A.pdf'));
    await tester.pump();
    expect(find.text('1 PDF seçildi.'), findsOneWidget);

    await _startGeneration(tester);

    expect(repository.lastRequest!.documentIds, ['doc-a']);
  });

  testWidgets('tek hazır PDF varsa seçici gizlenir', (tester) async {
    await _pumpDialog(tester, documents: [_document('doc-a', 'A.pdf')]);

    expect(find.byType(FilterChip), findsNothing);
  });

  testWidgets('sayfa aralığı isteğe page_start/page_end olarak eklenir', (
    tester,
  ) async {
    final repository = await _pumpDialog(tester);

    await tester.enterText(find.byKey(const Key('note-page-start')), '12');
    await tester.enterText(find.byKey(const Key('note-page-end')), '48');
    await _startGeneration(tester);

    final request = repository.lastRequest!;
    expect(request.pageStart, 12);
    expect(request.pageEnd, 48);
    expect(request.pageRangeLabel, 's. 12-48');
    expect(request.toJson()['page_start'], 12);
    expect(request.toJson()['page_end'], 48);
  });

  testWidgets('boş sayfa aralığı isteğe sayfa alanı eklemez', (tester) async {
    final repository = await _pumpDialog(tester);

    await _startGeneration(tester);

    final request = repository.lastRequest!;
    expect(request.pageStart, isNull);
    expect(request.pageEnd, isNull);
    expect(request.toJson().containsKey('page_start'), isFalse);
    expect(request.toJson().containsKey('page_end'), isFalse);
  });

  testWidgets('ters sayfa aralığında üretim başlamaz', (tester) async {
    final repository = await _pumpDialog(tester);

    await tester.enterText(find.byKey(const Key('note-page-start')), '40');
    await tester.enterText(find.byKey(const Key('note-page-end')), '10');
    await _startGeneration(tester);

    expect(find.text('Bitiş sayfası başlangıçtan küçük olamaz.'), findsOneWidget);
    expect(repository.lastRequest, isNull);
  });

  testWidgets('sayısal olmayan sayfa değeri reddedilir', (tester) async {
    await _pumpDialog(tester);

    await tester.enterText(find.byKey(const Key('note-page-start')), 'abc');
    await _startGeneration(tester);

    expect(find.text('Sayfa numaraları yalnızca rakam olmalı.'), findsOneWidget);
  });
}
