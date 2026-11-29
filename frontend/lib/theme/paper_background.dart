import 'dart:math';

import 'package:flutter/material.dart';

import 'app_theme.dart';

/// Uygulamanın atmosferini kuran zemin: hafif dikey gradyan + köşe ışıması +
/// ince "kağıt grain" dokusu. Düz tek renk zeminden kaçınmak için kullanılır.
class PaperBackground extends StatelessWidget {
  const PaperBackground({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;

    final base = isDark ? AppColors.dCanvas : AppColors.paper;
    final top = isDark ? const Color(0xFF181C16) : const Color(0xFFF7F3EA);
    final glow = isDark
        ? AppColors.dPine.withValues(alpha: 0.10)
        : AppColors.pine.withValues(alpha: 0.06);

    return DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [top, base],
        ),
      ),
      child: Stack(
        children: [
          // Sol üstten yayılan çok hafif sıcak ışıma — derinlik hissi.
          Positioned(
            top: -180,
            left: -160,
            child: Container(
              width: 520,
              height: 520,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                gradient: RadialGradient(
                  colors: [glow, glow.withValues(alpha: 0)],
                ),
              ),
            ),
          ),
          // Kağıt dokusu — deterministik, tek sefer çizilir.
          Positioned.fill(
            child: CustomPaint(
              painter: _GrainPainter(
                isDark: isDark,
                seed: 7,
              ),
            ),
          ),
          Positioned.fill(child: child),
        ],
      ),
    );
  }
}

class _GrainPainter extends CustomPainter {
  _GrainPainter({required this.isDark, required this.seed});

  final bool isDark;
  final int seed;

  @override
  void paint(Canvas canvas, Size size) {
    final random = Random(seed);
    final paint = Paint();

    // Ekran alanına göre nokta yoğunluğu; makul bir üst sınırla tutulur.
    final count = min(2200, (size.width * size.height / 900).round());
    final speckColor = isDark ? Colors.white : const Color(0xFF3A3020);

    for (var i = 0; i < count; i++) {
      final dx = random.nextDouble() * size.width;
      final dy = random.nextDouble() * size.height;
      final opacity = (isDark ? 0.020 : 0.035) * random.nextDouble();
      paint.color = speckColor.withValues(alpha: opacity);
      canvas.drawCircle(Offset(dx, dy), random.nextBool() ? 0.6 : 1.0, paint);
    }
  }

  @override
  bool shouldRepaint(covariant _GrainPainter oldDelegate) =>
      oldDelegate.isDark != isDark || oldDelegate.seed != seed;
}
