import 'package:drift/drift.dart';

import '../local/app_database.dart';
import '../models.dart';
import '../remote/api_client.dart';

/// Derslerde yerel-önce okuma, arka planda sunucu senkronu.
class CourseRepository {
  CourseRepository({required AppDatabase db, required ApiClient api})
    : _db = db,
      _api = api;

  final AppDatabase _db;
  final ApiClient _api;

  /// Drift'ten canlı akış: arayüz her zaman anında yerel veriyi görür.
  Stream<List<Course>> watchCourses() => _db.watchCourseSummaries();

  /// Sunucudaki dersleri yerel tabloya yazar (upsert).
  Future<void> refresh() async {
    final courses = await _api.listCourses();
    final now = DateTime.now();
    await _db.upsertCourses([
      for (final course in courses)
        LocalCoursesCompanion.insert(
          id: course.id,
          name: course.name,
          description: Value(course.description),
          createdAt: course.createdAt,
          updatedAt: course.updatedAt,
          syncedAt: Value(now),
        ),
    ]);
  }

  Future<Course> create({required String name, String description = ''}) async {
    final course = await _api.createCourse(name: name, description: description);
    await _store(course);
    return course;
  }

  Future<Course> update(
    Course course, {
    String? name,
    String? description,
  }) async {
    final updated = await _api.updateCourse(
      course.id,
      name: name,
      description: description,
    );
    await _store(updated);
    return updated;
  }

  Future<void> delete(Course course) async {
    await _api.deleteCourse(course.id);
    await _db.deleteCourseLocal(course.id);
  }

  Future<void> _store(Course course) async {
    await _db.upsertCourses([
      LocalCoursesCompanion.insert(
        id: course.id,
        name: course.name,
        description: Value(course.description),
        createdAt: course.createdAt,
        updatedAt: course.updatedAt,
        syncedAt: Value(DateTime.now()),
      ),
    ]);
  }
}
