import 'package:drift/native.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:rag_frontend/core/network/api_exception.dart';
import 'package:rag_frontend/data/local/app_database.dart';
import 'package:rag_frontend/data/models.dart';
import 'package:rag_frontend/data/remote/api_client.dart';
import 'package:rag_frontend/main.dart';
import 'package:rag_frontend/providers/app_providers.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Sunucu hiç yokmuş gibi davranan istemci.
class _OfflineApi extends ApiClient {
  _OfflineApi() : super(baseUrl: 'http://offline.test');

  @override
  Future<bool> isAlive({Duration timeout = const Duration(seconds: 4)}) async =>
      false;

  @override
  Future<List<Course>> listCourses() async => throw ApiException.network();

  @override
  Future<HealthStatus> health() async => throw ApiException.network();
}

void main() {
  testWidgets('çevrimdışıyken kabuk açılır ve önbellek çubuğunu gösterir', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({});
    final preferences = await SharedPreferences.getInstance();
    final database = AppDatabase(NativeDatabase.memory());
    addTearDown(database.close);

    tester.view.physicalSize = const Size(1280, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sharedPreferencesProvider.overrideWithValue(preferences),
          databaseProvider.overrideWithValue(database),
          apiClientProvider.overrideWithValue(_OfflineApi()),
        ],
        child: const DersAsistaniApp(),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    expect(find.textContaining('Çevrimdışı Mod'), findsOneWidget);
    expect(find.text('Derslerim'), findsWidgets);
    expect(find.text('Yeni Ders'), findsOneWidget);

    // Ağaç kaldırılınca SyncController zamanlayıcısı temizlenir.
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 1));
  });
}
