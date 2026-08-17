import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'app_config.dart';

/// Menüde listelenen bir ders.
class CourseSummary {
  const CourseSummary({
    required this.courseName,
    required this.chunkCount,
    required this.sourceFiles,
  });

  final String courseName;
  final int chunkCount;
  final List<String> sourceFiles;

  factory CourseSummary.fromJson(Map<String, dynamic> json) {
    return CourseSummary(
      courseName: (json['course_name'] ?? '').toString(),
      chunkCount: (json['chunk_count'] as num?)?.toInt() ?? 0,
      sourceFiles:
          (json['source_files'] as List<dynamic>? ?? const <dynamic>[])
              .map((item) => item.toString())
              .toList(),
    );
  }
}

/// RAG + LLM ile üretilen ders notu çıktısı.
class StudyNotes {
  const StudyNotes({
    required this.courseName,
    required this.summary,
    required this.examPoints,
    required this.chunkCount,
    required this.analyzedChunkCount,
    required this.sourceFiles,
    required this.studyFocus,
    required this.generatedAt,
    required this.cached,
  });

  final String courseName;
  final String summary;
  final String examPoints;
  final int chunkCount;
  final int analyzedChunkCount;
  final List<String> sourceFiles;
  final String studyFocus;
  final String generatedAt;
  final bool cached;

  factory StudyNotes.fromJson(Map<String, dynamic> json) {
    return StudyNotes(
      courseName: (json['course_name'] ?? '').toString(),
      summary: (json['summary'] ?? '').toString(),
      examPoints: (json['exam_points'] ?? '').toString(),
      chunkCount: (json['chunk_count'] as num?)?.toInt() ?? 0,
      analyzedChunkCount: (json['analyzed_chunk_count'] as num?)?.toInt() ?? 0,
      sourceFiles:
          (json['source_files'] as List<dynamic>? ?? const <dynamic>[])
              .map((item) => item.toString())
              .toList(),
      studyFocus: (json['study_focus'] ?? '').toString(),
      generatedAt: (json['generated_at'] ?? '').toString(),
      cached: json['cached'] == true,
    );
  }
}

/// Backend'den okunabilir bir hata mesajı taşımak için kullanılır.
class ApiException implements Exception {
  const ApiException(this.message);

  final String message;

  @override
  String toString() => message;
}

class ApiService {
  const ApiService._();

  /// Ders notu üretimi yerel Llama 3 ile yapıldığı için CPU'da dakikalar sürebilir.
  static const Duration _studyNotesTimeout = Duration(minutes: 15);
  static const Duration _uploadTimeout = Duration(minutes: 3);
  static const Duration _shortTimeout = Duration(seconds: 30);

  static Future<String> uploadPdf({
    required PlatformFile file,
    required String courseName,
    required String studyFocus,
  }) async {
    final request = http.MultipartRequest(
      'POST',
      AppConfig.endpoint('/api/v1/upload-pdf'),
    );

    request.fields['course_name'] = courseName;
    request.fields['study_focus'] = studyFocus;

    if (kIsWeb) {
      final bytes = file.bytes;
      if (bytes == null) {
        throw const ApiException('Web ortamında dosya verisi okunamadı.');
      }
      request.files.add(
        http.MultipartFile.fromBytes('pdf', bytes, filename: file.name),
      );
    } else {
      final path = file.path;
      if (path == null || path.isEmpty) {
        throw const ApiException('Dosya yolu bulunamadı.');
      }
      request.files.add(await http.MultipartFile.fromPath('pdf', path));
    }

    final streamed = await request.send().timeout(_uploadTimeout);
    final response = await http.Response.fromStream(streamed);
    final body = _decodeBody(response);

    if (!_isSuccess(response.statusCode)) {
      throw ApiException(_errorMessage(response, body));
    }

    return (body?['message'] ?? 'PDF başarıyla yüklendi.').toString();
  }

  static Future<List<CourseSummary>> fetchCourses() async {
    final response = await http
        .get(AppConfig.endpoint('/api/v1/courses'))
        .timeout(_shortTimeout);
    final body = _decodeBody(response);

    if (!_isSuccess(response.statusCode)) {
      throw ApiException(_errorMessage(response, body));
    }

    final courses = body?['courses'] as List<dynamic>? ?? const <dynamic>[];
    return courses
        .map((item) => CourseSummary.fromJson(item as Map<String, dynamic>))
        .toList();
  }

  static Future<StudyNotes> fetchStudyNotes(
    String courseName, {
    bool refresh = false,
  }) async {
    final response = await http
        .get(
          AppConfig.endpoint('/api/v1/study-notes', {
            'course_name': courseName,
            'refresh': refresh.toString(),
          }),
        )
        .timeout(_studyNotesTimeout);
    final body = _decodeBody(response);

    if (!_isSuccess(response.statusCode)) {
      throw ApiException(_errorMessage(response, body));
    }

    if (body == null) {
      throw const ApiException('Backend beklenmeyen bir yanıt döndürdü.');
    }

    return StudyNotes.fromJson(body);
  }

  static bool _isSuccess(int statusCode) =>
      statusCode >= 200 && statusCode < 300;

  static Map<String, dynamic>? _decodeBody(http.Response response) {
    if (response.bodyBytes.isEmpty) {
      return null;
    }

    try {
      // Türkçe karakterlerin bozulmaması için yanıtı açıkça UTF-8 olarak çözüyoruz.
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      return decoded is Map<String, dynamic> ? decoded : null;
    } on FormatException {
      return null;
    }
  }

  static String _errorMessage(http.Response response, Map<String, dynamic>? body) {
    final detail = body?['detail'];

    if (detail is String && detail.trim().isNotEmpty) {
      return detail;
    }

    if (detail is List && detail.isNotEmpty) {
      final first = detail.first;
      if (first is Map && first['msg'] != null) {
        return first['msg'].toString();
      }
    }

    return 'İstek başarısız oldu (${response.statusCode}).';
  }
}
