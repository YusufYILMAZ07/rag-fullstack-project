import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/data/remote/api_client.dart';

void main() {
  late List<http.Request> requests;

  ApiClient buildClient(
    Future<http.Response> Function(http.Request request) handler, {
    String baseUrl = 'http://localhost:8000/',
  }) {
    return ApiClient(
      baseUrl: baseUrl,
      httpClient: MockClient((request) {
        requests.add(request);
        return handler(request);
      }),
    );
  }

  setUp(() => requests = []);

  test('baseUrl sonundaki eğik çizgiyi temizler', () {
    final client = buildClient((request) async => http.Response('[]', 200));
    expect(client.baseUrl, 'http://localhost:8000');
    client.close();
  });

  test('GET /api/courses sayaçlarla birlikte çözümlenir', () async {
    final client = buildClient(
      (request) async => http.Response(
        jsonEncode([
          {
            'id': 'c1',
            'name': 'Analiz',
            'description': 'Türev ve integral',
            'created_at': '2026-02-01T10:00:00Z',
            'updated_at': '2026-02-02T10:00:00Z',
            'document_count': 2,
            'note_count': 3,
            'chunk_count': 42,
          },
        ]),
        200,
        headers: {'content-type': 'application/json'},
      ),
    );

    final courses = await client.listCourses();

    expect(requests.single.url.path, '/api/courses');
    expect(courses.single.id, 'c1');
    expect(courses.single.documentCount, 2);
    expect(courses.single.noteCount, 3);
    expect(courses.single.chunkCount, 42);
    client.close();
  });

  test('POST /api/courses JSON gövdesi gönderir', () async {
    final client = buildClient((request) async {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      return http.Response(
        jsonEncode({
          'id': 'c9',
          'name': body['name'],
          'description': body['description'],
          'created_at': '2026-02-01T10:00:00Z',
          'updated_at': '2026-02-01T10:00:00Z',
        }),
        201,
        headers: {'content-type': 'application/json'},
      );
    });

    final course = await client.createCourse(
      name: 'Fizik',
      description: 'Mekanik',
    );

    expect(requests.single.method, 'POST');
    expect(
      requests.single.headers['content-type'],
      contains('application/json'),
    );
    expect(course.name, 'Fizik');
    client.close();
  });

  test('sohbet geçmişi atıfları çözümlenir', () async {
    final client = buildClient(
      (request) async => http.Response(
        jsonEncode([
          {
            'id': 'm1',
            'course_id': 'c1',
            'session_id': 's1',
            'role': 'assistant',
            'content': 'Türev limit ile tanımlanır.',
            'citations': [
              {
                'doc_id': 'd1',
                'file_name': 'analiz.pdf',
                'page_number': 12,
                'chunk_id': 'k1',
                'snippet': 'Anlık değişim oranı…',
                'score': 0.87,
              },
            ],
            'model': 'qwen2.5:3b',
            'latency_ms': 900,
            'created_at': '2026-02-01T10:00:00Z',
          },
        ]),
        200,
        headers: {'content-type': 'application/json'},
      ),
    );

    final history = await client.chatHistory('c1');

    expect(requests.single.url.queryParameters['limit'], '100');
    final turn = history.single;
    expect(turn.isAssistant, isTrue);
    expect(turn.citations.single.label, '[analiz.pdf, s. 12]');
    expect(turn.citations.single.score, closeTo(0.87, 0.0001));
    client.close();
  });

  test('sağlık raporu bileşenleri çözümlenir', () async {
    final client = buildClient(
      (request) async => http.Response(
        jsonEncode({
          'status': 'degraded',
          'app': 'Ders Asistanı',
          'version': '0.2.0',
          'models': {
            'llm': 'qwen2.5:3b',
            'embedding': 'bge-m3',
            'embedding_dim': 1024,
            'num_ctx': 8192,
          },
          'components': [
            {'name': 'ollama', 'state': 'ok', 'detail': 'çalışıyor'},
            {'name': 'ocr', 'state': 'degraded', 'detail': 'kurulu değil'},
          ],
        }),
        200,
        headers: {'content-type': 'application/json'},
      ),
    );

    final health = await client.health();

    expect(health.isOk, isFalse);
    expect(health.llmModel, 'qwen2.5:3b');
    expect(health.embeddingModel, 'bge-m3');
    expect(health.component('ollama')?.isOk, isTrue);
    expect(health.component('ocr')?.state, 'degraded');
    client.close();
  });

  test('hata zarfı ApiException ayrıntılarına dönüşür', () async {
    final client = buildClient(
      (request) async => http.Response(
        jsonEncode({
          'error': {
            'code': 'conflict',
            'message': 'Bu PDF zaten yüklü.',
            'details': {'file_name': 'analiz.pdf'},
          },
        }),
        409,
        headers: {'content-type': 'application/json'},
      ),
    );

    await expectLater(
      client.listCourses(),
      throwsA(
        isA<ApiException>()
            .having((error) => error.isConflict, 'isConflict', isTrue)
            .having((error) => error.code, 'code', 'conflict')
            .having(
              (error) => error.conflictFileName,
              'file_name',
              'analiz.pdf',
            ),
      ),
    );
    client.close();
  });

  test('dışa aktarma dosya adı RFC 5987 başlığından okunur', () async {
    final client = buildClient(
      (request) async => http.Response.bytes(
        Uint8List.fromList(utf8.encode('%PDF-1.7')),
        200,
        headers: {
          'content-type': 'application/pdf',
          'content-disposition':
              "attachment; filename*=UTF-8''t%C3%BCrev-notu.pdf",
        },
      ),
    );

    final file = await client.exportNote('n1', format: 'pdf');

    expect(requests.single.url.queryParameters['format'], 'pdf');
    expect(file.filename, 'türev-notu.pdf');
    expect(file.isPdf, isTrue);
    expect(file.bytes, isNotEmpty);
    client.close();
  });

  test('Content-Disposition düz dosya adı da desteklenir', () {
    expect(
      ApiClient.filenameFromDisposition('attachment; filename="not.md"'),
      'not.md',
    );
    expect(ApiClient.filenameFromDisposition(null), isNull);
  });

  test('GET /api/courses/{id}/quiz limit parametresi ile çözümlenir', () async {

    final client = buildClient(
      (request) async => http.Response(
        jsonEncode([
          {
            'id': 'q1',
            'course_id': 'c1',
            'question': 'Türevin tanımı?',
            'options': ['Limit', 'Toplam', 'Çarpım', 'Bölüm'],
            'correct_index': 0,
            'explanation': 'Türev limit ile tanımlanır.',
            'source_ref': 'analiz.pdf, s. 3',
            'created_at': '2026-02-01T10:00:00Z',
          },
        ]),
        200,
        headers: {'content-type': 'application/json'},
      ),
    );

    final quiz = await client.courseQuiz('c1', limit: 3);

    expect(requests.single.url.path, '/api/courses/c1/quiz');
    expect(requests.single.url.queryParameters['limit'], '3');
    expect(quiz.single.options, hasLength(4));
    expect(quiz.single.correctIndex, 0);
    client.close();
  });
}
