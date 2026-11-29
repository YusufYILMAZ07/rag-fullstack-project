import 'package:flutter/material.dart';

/// Uygulamanın görsel dili.
///
/// Konsept: dijital bir "çalışma masası" — sıcak parşömen zemin, koyu mürekkep
/// metin, akademik çam yeşili birincil renk ve sınav uyarıları için pas tonu.
/// Bilinçli olarak jenerik "beyaz üzerine mor gradyan" dilinden uzak durulur.
class AppColors {
  const AppColors._();

  // Açık tema — parşömen & mürekkep
  static const Color paper = Color(0xFFF3EFE6);
  static const Color surface = Color(0xFFFCFAF5);
  static const Color surfaceAlt = Color(0xFFF6F1E7);
  static const Color ink = Color(0xFF211C15);
  static const Color inkSoft = Color(0xFF4A4237);
  static const Color inkMuted = Color(0xFF837B6C);
  static const Color line = Color(0xFFE4DDCE);
  static const Color lineStrong = Color(0xFFD3C9B4);

  // Birincil — derin çam yeşili
  static const Color pine = Color(0xFF1C5A46);
  static const Color pineDeep = Color(0xFF123E30);
  static const Color pineSoft = Color(0xFFDCEAE3);
  static const Color onPine = Color(0xFFF6FBF8);

  // İkincil aksan — pas / kiremit (sınav vurguları)
  static const Color rust = Color(0xFFA8481E);
  static const Color rustSoft = Color(0xFFF3E1D5);

  // Üçüncül — eskitilmiş altın (ince vurgular, rozetler)
  static const Color gold = Color(0xFF9A7B23);
  static const Color goldSoft = Color(0xFFF0E7CC);

  // Koyu tema — gece zeytini
  static const Color dCanvas = Color(0xFF141712);
  static const Color dSurface = Color(0xFF1C201A);
  static const Color dSurfaceAlt = Color(0xFF232821);
  static const Color dInk = Color(0xFFECE7DA);
  static const Color dInkMuted = Color(0xFF9C9587);
  static const Color dLine = Color(0xFF2E332B);
  static const Color dPine = Color(0xFF74C4A6);
  static const Color dPineSoft = Color(0xFF1E3A30);
  static const Color dRust = Color(0xFFE4996A);
  static const Color dRustSoft = Color(0xFF3A281D);
}

/// Yatay boşluk ve köşe yarıçapı için tutarlı ölçek.
class AppSpacing {
  const AppSpacing._();

  static const double xs = 6;
  static const double sm = 12;
  static const double md = 20;
  static const double lg = 32;
  static const double xl = 48;

  static const double radiusSm = 12;
  static const double radiusMd = 18;
  static const double radiusLg = 26;
}

class AppTheme {
  const AppTheme._();

  static const String displayFont = 'Display';
  static const String sansFont = 'Sans';
  static const String readingFont = 'Reading';

  static ThemeData light() {
    const scheme = ColorScheme(
      brightness: Brightness.light,
      primary: AppColors.pine,
      onPrimary: AppColors.onPine,
      primaryContainer: AppColors.pineSoft,
      onPrimaryContainer: AppColors.pineDeep,
      secondary: AppColors.rust,
      onSecondary: Color(0xFFFDF6F1),
      secondaryContainer: AppColors.rustSoft,
      onSecondaryContainer: Color(0xFF5A2410),
      tertiary: AppColors.gold,
      onTertiary: Color(0xFFFFFBF0),
      error: Color(0xFFB23A2E),
      onError: Color(0xFFFFF5F3),
      surface: AppColors.surface,
      onSurface: AppColors.ink,
      onSurfaceVariant: AppColors.inkSoft,
      outline: AppColors.lineStrong,
      outlineVariant: AppColors.line,
    );

    return _base(scheme, AppColors.paper, AppColors.inkMuted);
  }

  static ThemeData dark() {
    const scheme = ColorScheme(
      brightness: Brightness.dark,
      primary: AppColors.dPine,
      onPrimary: Color(0xFF06231A),
      primaryContainer: AppColors.dPineSoft,
      onPrimaryContainer: Color(0xFFCDEBDF),
      secondary: AppColors.dRust,
      onSecondary: Color(0xFF3A1C0C),
      secondaryContainer: AppColors.dRustSoft,
      onSecondaryContainer: Color(0xFFF6D9C6),
      tertiary: Color(0xFFD8B968),
      onTertiary: Color(0xFF2C2408),
      error: Color(0xFFE79188),
      onError: Color(0xFF3A0E09),
      surface: AppColors.dSurface,
      onSurface: AppColors.dInk,
      onSurfaceVariant: AppColors.dInkMuted,
      outline: Color(0xFF3E463A),
      outlineVariant: AppColors.dLine,
    );

    return _base(scheme, AppColors.dCanvas, AppColors.dInkMuted);
  }

  static ThemeData _base(ColorScheme scheme, Color canvas, Color mutedText) {
    final textTheme = _buildTextTheme(scheme.onSurface, mutedText);

    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      scaffoldBackgroundColor: canvas,
      fontFamily: sansFont,
      textTheme: textTheme,
      splashFactory: InkSparkle.splashFactory,
      appBarTheme: AppBarTheme(
        backgroundColor: Colors.transparent,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        centerTitle: false,
        iconTheme: IconThemeData(color: scheme.onSurface),
        titleTextStyle: textTheme.titleLarge,
      ),
      cardTheme: CardThemeData(
        color: scheme.surface,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppSpacing.radiusLg),
          side: BorderSide(color: scheme.outlineVariant),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: scheme.brightness == Brightness.light
            ? AppColors.surfaceAlt
            : AppColors.dSurfaceAlt,
        labelStyle: textTheme.labelLarge?.copyWith(color: mutedText),
        floatingLabelStyle: textTheme.labelLarge?.copyWith(color: scheme.primary),
        hintStyle: textTheme.bodyMedium?.copyWith(color: mutedText),
        helperStyle: textTheme.bodySmall?.copyWith(color: mutedText),
        helperMaxLines: 3,
        contentPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 18),
        border: _inputBorder(scheme.outlineVariant),
        enabledBorder: _inputBorder(scheme.outlineVariant),
        focusedBorder: _inputBorder(scheme.primary, width: 1.8),
        errorBorder: _inputBorder(scheme.error),
        focusedErrorBorder: _inputBorder(scheme.error, width: 1.8),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          backgroundColor: scheme.primary,
          foregroundColor: scheme.onPrimary,
          textStyle: textTheme.labelLarge?.copyWith(
            fontWeight: FontWeight.w600,
            letterSpacing: 0.2,
          ),
          padding: const EdgeInsets.symmetric(horizontal: 26, vertical: 18),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: scheme.onSurface,
          side: BorderSide(color: scheme.outline),
          textStyle: textTheme.labelLarge,
          padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 18),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          foregroundColor: scheme.primary,
          textStyle: textTheme.labelLarge,
        ),
      ),
      snackBarTheme: SnackBarThemeData(
        behavior: SnackBarBehavior.floating,
        backgroundColor: scheme.onSurface,
        contentTextStyle: textTheme.bodyMedium?.copyWith(color: scheme.surface),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
        ),
      ),
      dividerTheme: DividerThemeData(
        color: scheme.outlineVariant,
        thickness: 1,
        space: 1,
      ),
      iconTheme: IconThemeData(color: scheme.onSurfaceVariant),
      progressIndicatorTheme: ProgressIndicatorThemeData(color: scheme.primary),
    );
  }

  static OutlineInputBorder _inputBorder(Color color, {double width = 1.2}) {
    return OutlineInputBorder(
      borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
      borderSide: BorderSide(color: color, width: width),
    );
  }

  static TextTheme _buildTextTheme(Color ink, Color muted) {
    // Display -> Instrument Serif (tek ağırlık, karakteri boyutla taşır)
    // titles/body/labels -> IBM Plex Sans
    return TextTheme(
      displayLarge: TextStyle(
        fontFamily: displayFont,
        fontSize: 60,
        height: 1.02,
        letterSpacing: -0.5,
        color: ink,
      ),
      displayMedium: TextStyle(
        fontFamily: displayFont,
        fontSize: 46,
        height: 1.05,
        letterSpacing: -0.3,
        color: ink,
      ),
      displaySmall: TextStyle(
        fontFamily: displayFont,
        fontSize: 36,
        height: 1.08,
        color: ink,
      ),
      headlineMedium: TextStyle(
        fontFamily: displayFont,
        fontSize: 30,
        height: 1.1,
        color: ink,
      ),
      headlineSmall: TextStyle(
        fontFamily: displayFont,
        fontSize: 25,
        height: 1.15,
        color: ink,
      ),
      titleLarge: TextStyle(
        fontFamily: sansFont,
        fontSize: 19,
        fontWeight: FontWeight.w600,
        letterSpacing: -0.1,
        color: ink,
      ),
      titleMedium: TextStyle(
        fontFamily: sansFont,
        fontSize: 16,
        fontWeight: FontWeight.w600,
        color: ink,
      ),
      titleSmall: TextStyle(
        fontFamily: sansFont,
        fontSize: 14,
        fontWeight: FontWeight.w600,
        color: ink,
      ),
      bodyLarge: TextStyle(
        fontFamily: sansFont,
        fontSize: 16,
        height: 1.55,
        color: ink,
      ),
      bodyMedium: TextStyle(
        fontFamily: sansFont,
        fontSize: 14.5,
        height: 1.55,
        color: ink,
      ),
      bodySmall: TextStyle(
        fontFamily: sansFont,
        fontSize: 12.5,
        height: 1.45,
        color: muted,
      ),
      labelLarge: TextStyle(
        fontFamily: sansFont,
        fontSize: 14,
        fontWeight: FontWeight.w500,
        color: ink,
      ),
      labelMedium: TextStyle(
        fontFamily: sansFont,
        fontSize: 12,
        fontWeight: FontWeight.w600,
        letterSpacing: 1.0,
        color: muted,
      ),
      labelSmall: TextStyle(
        fontFamily: sansFont,
        fontSize: 11,
        fontWeight: FontWeight.w500,
        letterSpacing: 0.4,
        color: muted,
      ),
    );
  }
}
