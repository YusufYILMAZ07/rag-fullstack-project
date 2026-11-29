/// SM-2 (SuperMemo 2) — backend `app/services/srs.py` ile birebir aynı.
///
/// Kalite puanı (`quality`): 0-2 tekrar gerekli, 3 zor, 4 iyi, 5 kolay.
/// Kolaylık katsayısı 1.3'ün altına inmez; yanlış cevapta seri sıfırlanır.
library;

class Sm2Result {
  const Sm2Result({
    required this.easeFactor,
    required this.intervalDays,
    required this.repetitions,
    required this.dueAt,
    required this.quality,
  });

  final double easeFactor;
  final int intervalDays;
  final int repetitions;
  final DateTime dueAt;
  final int quality;
}

class Sm2 {
  const Sm2._();

  static const double minEase = 1.3;
  static const double defaultEase = 2.5;

  /// Bir tekrarı işler ve kartın yeni durumunu döndürür.
  static Sm2Result review({
    required double easeFactor,
    required int intervalDays,
    required int repetitions,
    required int quality,
    DateTime? now,
  }) {
    final score = quality.clamp(0, 5);
    final moment = (now ?? DateTime.now()).toUtc();

    var ease = easeFactor == 0 ? defaultEase : easeFactor;
    if (ease < minEase) {
      ease = minEase;
    }
    var reps = repetitions < 0 ? 0 : repetitions;
    var interval = intervalDays < 0 ? 0 : intervalDays;

    if (score < 3) {
      reps = 0;
      interval = 1;
    } else {
      ease = ease + (0.1 - (5 - score) * (0.08 + (5 - score) * 0.02));
      if (ease < minEase) {
        ease = minEase;
      }
      ease = _round(ease, 4);
      if (reps == 0) {
        interval = 1;
      } else if (reps == 1) {
        interval = 6;
      } else {
        final grown = (interval * ease).round();
        interval = grown < 1 ? 1 : grown;
      }
      reps += 1;
    }

    return Sm2Result(
      easeFactor: _round(ease, 4),
      intervalDays: interval,
      repetitions: reps,
      dueAt: moment.add(Duration(days: interval)),
      quality: score,
    );
  }

  static double _round(double value, int digits) {
    final factor = _pow10(digits);
    return (value * factor).round() / factor;
  }

  static double _pow10(int exponent) {
    var result = 1.0;
    for (var i = 0; i < exponent; i++) {
      result *= 10;
    }
    return result;
  }
}
