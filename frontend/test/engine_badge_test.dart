import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:rag_frontend/features/common/widgets/engine_badge.dart';

Widget _host(Widget child) => MaterialApp(
  home: Scaffold(body: Center(child: child)),
);

void main() {
  testWidgets('bulut motoru sağlayıcı adıyla gösterilir', (tester) async {
    await tester.pumpWidget(
      _host(const EngineBadge(engine: 'cloud', provider: 'gemini')),
    );

    expect(find.text('Bulut · gemini'), findsOneWidget);
    expect(find.byIcon(Icons.cloud_queue_rounded), findsOneWidget);
  });

  testWidgets('fallback yanıtı yerel motor + uyarı durumuyla gösterilir', (
    tester,
  ) async {
    await tester.pumpWidget(
      _host(
        const EngineBadge(
          engine: 'offline',
          model: 'qwen2.5:3b',
          fallbackUsed: true,
        ),
      ),
    );

    expect(find.text('Yerel · qwen2.5:3b · fallback'), findsOneWidget);
    expect(find.byIcon(Icons.memory_rounded), findsOneWidget);
  });

  testWidgets('motor bilinmiyorsa rozet çizilmez', (tester) async {
    await tester.pumpWidget(_host(const EngineBadge(engine: '')));

    expect(find.byType(Tooltip), findsNothing);
  });

  testWidgets('fallback bildirimi nedeni gösterir', (tester) async {
    await tester.pumpWidget(
      _host(const EngineFallbackNotice(reason: 'zaman aşımı')),
    );

    expect(
      find.textContaining('Bulut yanıt vermedi; yerel modele geçildi'),
      findsOneWidget,
    );
    expect(find.textContaining('zaman aşımı'), findsOneWidget);
  });

  testWidgets('fallback bildirimi nedeni yoksa genel metin gösterir', (
    tester,
  ) async {
    await tester.pumpWidget(_host(const EngineFallbackNotice()));

    expect(
      find.text('Bulut yanıt vermedi; yanıt yerel modelle üretildi.'),
      findsOneWidget,
    );
  });
}
