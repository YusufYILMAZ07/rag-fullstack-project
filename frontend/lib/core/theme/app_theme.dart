import 'package:flutter/material.dart';

/// Akademik, okunaklı Material 3 teması: aydınlık + karanlık.
///
/// Tipografi üç role ayrılmıştır:
/// * `Display` — Instrument Serif: başlıklar
/// * `Sans` — IBM Plex Sans: arayüz metni
/// * `Reading` — IBM Plex Serif: uzun okuma (not/sohbet gövdesi)
class AppTheme {
  const AppTheme._();

  /// Marka rengi: koyu petrol mavisi (okunabilir, göz yormayan akademik ton).
  static const Color seed = Color(0xFF2F5D8A);
  static const Color accent = Color(0xFFB07D3C);

  static ThemeData light() => _build(Brightness.light);

  static ThemeData dark() => _build(Brightness.dark);

  static const TextStyle reading = TextStyle(
    fontFamily: 'Reading',
    fontSize: 15.5,
    height: 1.7,
  );

  static const TextStyle mono = TextStyle(
    fontFamily: 'monospace',
    fontSize: 13,
    height: 1.5,
  );

  static ThemeData _build(Brightness brightness) {
    final isDark = brightness == Brightness.dark;
    final scheme = ColorScheme.fromSeed(
      seedColor: seed,
      brightness: brightness,
      secondary: accent,
    );
    final base = ThemeData(useMaterial3: true, colorScheme: scheme);
    final surface = isDark ? const Color(0xFF11161C) : const Color(0xFFF7F5F1);
    final card = isDark ? const Color(0xFF182028) : Colors.white;
    final border = isDark ? const Color(0xFF2A3540) : const Color(0xFFE2DED6);
    final textTheme = _textTheme(base.textTheme, scheme, isDark);

    return base.copyWith(
      scaffoldBackgroundColor: surface,
      canvasColor: surface,
      textTheme: textTheme,
      splashFactory: InkSparkle.splashFactory,
      appBarTheme: AppBarTheme(
        backgroundColor: surface,
        surfaceTintColor: Colors.transparent,
        foregroundColor: scheme.onSurface,
        elevation: 0,
        scrolledUnderElevation: 0.5,
        centerTitle: false,
        titleTextStyle: textTheme.headlineSmall,
      ),
      cardTheme: CardThemeData(
        color: card,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(18),
          side: BorderSide(color: border),
        ),
      ),
      dividerTheme: DividerThemeData(color: border, thickness: 1, space: 1),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: isDark ? const Color(0xFF1D262F) : Colors.white,
        contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: BorderSide(color: border),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: BorderSide(color: border),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(12),
          borderSide: BorderSide(color: scheme.primary, width: 1.6),
        ),
        labelStyle: TextStyle(color: scheme.onSurfaceVariant),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          textStyle: const TextStyle(
            fontFamily: 'Sans',
            fontWeight: FontWeight.w600,
            fontSize: 14,
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
          side: BorderSide(color: border),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
          textStyle: const TextStyle(
            fontFamily: 'Sans',
            fontWeight: FontWeight.w600,
            fontSize: 14,
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          textStyle: const TextStyle(
            fontFamily: 'Sans',
            fontWeight: FontWeight.w600,
            fontSize: 13,
          ),
        ),
      ),
      chipTheme: base.chipTheme.copyWith(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(999)),
        side: BorderSide(color: border),
        labelStyle: textTheme.labelMedium,
      ),
      navigationRailTheme: NavigationRailThemeData(
        backgroundColor: isDark
            ? const Color(0xFF0D1217)
            : const Color(0xFFF1EEE8),
        indicatorColor: scheme.primary.withValues(alpha: 0.14),
        selectedIconTheme: IconThemeData(color: scheme.primary),
        selectedLabelTextStyle: textTheme.labelMedium?.copyWith(
          color: scheme.primary,
          fontWeight: FontWeight.w700,
        ),
        unselectedLabelTextStyle: textTheme.labelMedium,
      ),
      navigationBarTheme: NavigationBarThemeData(
        backgroundColor: isDark
            ? const Color(0xFF0D1217)
            : const Color(0xFFF1EEE8),
        indicatorColor: scheme.primary.withValues(alpha: 0.14),
        labelTextStyle: WidgetStatePropertyAll(textTheme.labelMedium),
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: card,
        surfaceTintColor: Colors.transparent,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
        titleTextStyle: textTheme.titleLarge,
      ),
      tooltipTheme: TooltipThemeData(
        decoration: BoxDecoration(
          color: scheme.inverseSurface,
          borderRadius: BorderRadius.circular(8),
        ),
        textStyle: TextStyle(color: scheme.onInverseSurface, fontSize: 12),
      ),
      snackBarTheme: SnackBarThemeData(
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
      progressIndicatorTheme: ProgressIndicatorThemeData(
        linearMinHeight: 6,
        borderRadius: BorderRadius.circular(999),
      ),
    );
  }

  static TextTheme _textTheme(
    TextTheme base,
    ColorScheme scheme,
    bool isDark,
  ) {
    final display = isDark ? const Color(0xFFF3EFE7) : const Color(0xFF1B2026);
    return TextTheme(
      displayLarge: TextStyle(
        fontFamily: 'Display',
        fontSize: 44,
        height: 1.08,
        letterSpacing: -0.5,
        color: display,
      ),
      displayMedium: TextStyle(
        fontFamily: 'Display',
        fontSize: 34,
        height: 1.12,
        color: display,
      ),
      headlineLarge: TextStyle(
        fontFamily: 'Display',
        fontSize: 30,
        height: 1.15,
        color: display,
      ),
      headlineMedium: TextStyle(
        fontFamily: 'Display',
        fontSize: 26,
        height: 1.18,
        color: display,
      ),
      headlineSmall: TextStyle(
        fontFamily: 'Display',
        fontSize: 23,
        height: 1.2,
        color: display,
      ),
      titleLarge: TextStyle(
        fontFamily: 'Sans',
        fontSize: 19,
        fontWeight: FontWeight.w700,
        color: display,
      ),
      titleMedium: TextStyle(
        fontFamily: 'Sans',
        fontSize: 15.5,
        fontWeight: FontWeight.w600,
        color: display,
      ),
      titleSmall: TextStyle(
        fontFamily: 'Sans',
        fontSize: 13.5,
        fontWeight: FontWeight.w600,
        color: display,
      ),
      bodyLarge: TextStyle(
        fontFamily: 'Sans',
        fontSize: 15,
        height: 1.55,
        color: display,
      ),
      bodyMedium: TextStyle(
        fontFamily: 'Sans',
        fontSize: 14,
        height: 1.5,
        color: display,
      ),
      bodySmall: TextStyle(
        fontFamily: 'Sans',
        fontSize: 12.5,
        height: 1.4,
        color: scheme.onSurfaceVariant,
      ),
      labelLarge: TextStyle(
        fontFamily: 'Sans',
        fontSize: 13.5,
        fontWeight: FontWeight.w600,
        color: display,
      ),
      labelMedium: TextStyle(
        fontFamily: 'Sans',
        fontSize: 12,
        fontWeight: FontWeight.w600,
        color: scheme.onSurfaceVariant,
      ),
      labelSmall: TextStyle(
        fontFamily: 'Sans',
        fontSize: 11,
        fontWeight: FontWeight.w500,
        color: scheme.onSurfaceVariant,
      ),
    );
  }
}
