import 'package:flutter/material.dart';

import '../api_service.dart';
import '../study_notes_screen.dart';
import '../theme/app_theme.dart';
import '../theme/paper_background.dart';

/// Uygulamanın responsive kabuğu.
///
/// - Geniş ekran (>= [_wideBreakpoint]): kalıcı sol kenar çubuğu + içerik.
/// - Dar ekran: üst çubuk + açılır menü (drawer).
///
/// Kenar çubuğu ders listesini içerir ve gezinmeyi yönetir; her ekran yalnızca
/// kendi içeriğini ([child]) verir.
class AppScaffold extends StatelessWidget {
  const AppScaffold({
    super.key,
    required this.child,
    this.activeCourseName,
    this.title,
    this.actions,
  });

  /// Kenar çubuğunda hangi öğenin aktif olduğunu belirler. null → "PDF Yükle".
  final String? activeCourseName;
  final String? title;
  final List<Widget>? actions;
  final Widget child;

  static const double _wideBreakpoint = 900;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final isWide = constraints.maxWidth >= _wideBreakpoint;

        if (isWide) {
          return Scaffold(
            body: PaperBackground(
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  SizedBox(
                    width: 312,
                    child: _Sidebar(activeCourseName: activeCourseName),
                  ),
                  Expanded(
                    child: Column(
                      children: [
                        if (title != null || (actions?.isNotEmpty ?? false))
                          _ContentHeader(title: title, actions: actions),
                        Expanded(child: child),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          );
        }

        return Scaffold(
          appBar: AppBar(
            title: Text(title ?? 'Ders Asistanı'),
            actions: actions,
          ),
          drawer: Drawer(
            width: 312,
            backgroundColor: Colors.transparent,
            child: _Sidebar(activeCourseName: activeCourseName, inDrawer: true),
          ),
          body: PaperBackground(child: child),
        );
      },
    );
  }
}

class _ContentHeader extends StatelessWidget {
  const _ContentHeader({this.title, this.actions});

  final String? title;
  final List<Widget>? actions;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(AppSpacing.xl, AppSpacing.lg, AppSpacing.xl, 0),
      child: Row(
        children: [
          if (title != null)
            Expanded(
              child: Text(
                title!,
                style: theme.textTheme.displaySmall,
              ),
            )
          else
            const Spacer(),
          ...?actions,
        ],
      ),
    );
  }
}

class _Sidebar extends StatefulWidget {
  const _Sidebar({this.activeCourseName, this.inDrawer = false});

  final String? activeCourseName;
  final bool inDrawer;

  @override
  State<_Sidebar> createState() => _SidebarState();
}

class _SidebarState extends State<_Sidebar> {
  late Future<List<CourseSummary>> _coursesFuture;

  @override
  void initState() {
    super.initState();
    _coursesFuture = ApiService.fetchCourses();
  }

  void _reload() {
    setState(() {
      _coursesFuture = ApiService.fetchCourses();
    });
  }

  void _closeDrawerIfNeeded() {
    if (widget.inDrawer) {
      Navigator.of(context).pop();
    }
  }

  void _goToUpload() {
    _closeDrawerIfNeeded();
    Navigator.of(context).popUntil((route) => route.isFirst);
  }

  void _openCourse(CourseSummary course) {
    _closeDrawerIfNeeded();
    if (course.courseName == widget.activeCourseName) {
      return;
    }

    final route = MaterialPageRoute<void>(
      builder: (_) => StudyNotesScreen(courseName: course.courseName),
    );

    // Ders notu sayfasındayken başka bir derse geçiyorsak yığını büyütmeyelim.
    if (widget.activeCourseName != null) {
      Navigator.of(context).pushReplacement(route);
    } else {
      Navigator.of(context).push(route);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final isDark = theme.brightness == Brightness.dark;

    // Drawer'da (dar ekran) arka planı opak tut: aksi halde altındaki içerik
    // yarı saydamdan görünür. Geniş ekrandaki kalıcı panelde ise hafif cam efekti.
    final Color panelColor = widget.inDrawer
        ? scheme.surface
        : (isDark
            ? Colors.black.withValues(alpha: 0.18)
            : Colors.white.withValues(alpha: 0.45));

    return Container(
      decoration: BoxDecoration(
        color: panelColor,
        border: Border(
          right: BorderSide(color: scheme.outlineVariant),
        ),
      ),
      child: SafeArea(
        right: false,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _buildBrand(theme),
            const SizedBox(height: 8),
            _NavTile(
              icon: Icons.upload_file_rounded,
              label: 'PDF Yükle',
              active: widget.activeCourseName == null,
              onTap: _goToUpload,
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 22, 16, 10),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      'DERSLERİN',
                      style: theme.textTheme.labelMedium?.copyWith(letterSpacing: 1.4),
                    ),
                  ),
                  _IconGhostButton(
                    icon: Icons.refresh_rounded,
                    tooltip: 'Listeyi yenile',
                    onTap: _reload,
                  ),
                ],
              ),
            ),
            Expanded(child: _buildCourseList(theme)),
            _buildFooter(theme),
          ],
        ),
      ),
    );
  }

  Widget _buildBrand(ThemeData theme) {
    final scheme = theme.colorScheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(24, 26, 20, 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 42,
            height: 42,
            decoration: BoxDecoration(
              color: scheme.primary,
              borderRadius: BorderRadius.circular(13),
              boxShadow: [
                BoxShadow(
                  color: scheme.primary.withValues(alpha: 0.35),
                  blurRadius: 16,
                  offset: const Offset(0, 6),
                ),
              ],
            ),
            child: Icon(Icons.menu_book_rounded, color: scheme.onPrimary, size: 22),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Ders Asistanı',
                  style: theme.textTheme.headlineSmall?.copyWith(fontSize: 22),
                ),
                Text(
                  'özet & sınav rehberi',
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildCourseList(ThemeData theme) {
    return FutureBuilder<List<CourseSummary>>(
      future: _coursesFuture,
      builder: (context, snapshot) {
        if (snapshot.connectionState == ConnectionState.waiting) {
          return const Center(
            child: Padding(
              padding: EdgeInsets.all(24),
              child: SizedBox(
                width: 22,
                height: 22,
                child: CircularProgressIndicator(strokeWidth: 2.4),
              ),
            ),
          );
        }

        if (snapshot.hasError) {
          return _SidebarMessage(
            icon: Icons.cloud_off_rounded,
            title: 'Bağlantı yok',
            detail: 'Ders listesi alınamadı.',
            actionLabel: 'Tekrar dene',
            onAction: _reload,
          );
        }

        final courses = snapshot.data ?? const <CourseSummary>[];
        if (courses.isEmpty) {
          return const _SidebarMessage(
            icon: Icons.auto_stories_outlined,
            title: 'Henüz ders yok',
            detail: 'Bir PDF yükleyince dersler burada belirir.',
          );
        }

        return ListView.builder(
          padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
          itemCount: courses.length,
          itemBuilder: (context, index) {
            final course = courses[index];
            return _CourseTile(
              course: course,
              active: course.courseName == widget.activeCourseName,
              onTap: () => _openCourse(course),
            );
          },
        );
      },
    );
  }

  Widget _buildFooter(ThemeData theme) {
    return Container(
      padding: const EdgeInsets.fromLTRB(24, 12, 24, 18),
      decoration: BoxDecoration(
        border: Border(top: BorderSide(color: theme.colorScheme.outlineVariant)),
      ),
      child: Row(
        children: [
          Icon(Icons.shield_moon_outlined, size: 15, color: theme.colorScheme.onSurfaceVariant),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              'Yerel çalışır · Llama 3',
              style: theme.textTheme.labelSmall,
            ),
          ),
        ],
      ),
    );
  }
}

class _NavTile extends StatelessWidget {
  const _NavTile({
    required this.icon,
    required this.label,
    required this.active,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12),
      child: Material(
        color: active ? scheme.primaryContainer : Colors.transparent,
        borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            child: Row(
              children: [
                Icon(
                  icon,
                  size: 20,
                  color: active ? scheme.primary : scheme.onSurfaceVariant,
                ),
                const SizedBox(width: 12),
                Text(
                  label,
                  style: theme.textTheme.labelLarge?.copyWith(
                    color: active ? scheme.onPrimaryContainer : scheme.onSurface,
                    fontWeight: active ? FontWeight.w600 : FontWeight.w500,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _CourseTile extends StatelessWidget {
  const _CourseTile({
    required this.course,
    required this.active,
    required this.onTap,
  });

  final CourseSummary course;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;

    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: Material(
        color: active ? scheme.primaryContainer : Colors.transparent,
        borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(AppSpacing.radiusSm),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 11, 12, 11),
            child: Row(
              children: [
                Container(
                  width: 4,
                  height: 34,
                  decoration: BoxDecoration(
                    color: active ? scheme.primary : Colors.transparent,
                    borderRadius: BorderRadius.circular(4),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        course.courseName,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.titleSmall?.copyWith(
                          color: active ? scheme.onPrimaryContainer : scheme.onSurface,
                          fontWeight: active ? FontWeight.w700 : FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 1),
                      Text(
                        '${course.chunkCount} bölüm',
                        style: theme.textTheme.labelSmall,
                      ),
                    ],
                  ),
                ),
                Icon(
                  Icons.arrow_forward_ios_rounded,
                  size: 12,
                  color: active ? scheme.primary : scheme.onSurfaceVariant.withValues(alpha: 0.5),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _IconGhostButton extends StatelessWidget {
  const _IconGhostButton({required this.icon, required this.tooltip, required this.onTap});

  final IconData icon;
  final String tooltip;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return IconButton(
      tooltip: tooltip,
      icon: Icon(icon, size: 18),
      visualDensity: VisualDensity.compact,
      color: Theme.of(context).colorScheme.onSurfaceVariant,
      onPressed: onTap,
    );
  }
}

class _SidebarMessage extends StatelessWidget {
  const _SidebarMessage({
    required this.icon,
    required this.title,
    required this.detail,
    this.actionLabel,
    this.onAction,
  });

  final IconData icon;
  final String title;
  final String detail;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 30, color: theme.colorScheme.onSurfaceVariant),
            const SizedBox(height: 12),
            Text(title, textAlign: TextAlign.center, style: theme.textTheme.titleSmall),
            const SizedBox(height: 4),
            Text(detail, textAlign: TextAlign.center, style: theme.textTheme.bodySmall),
            if (actionLabel != null && onAction != null) ...[
              const SizedBox(height: 10),
              TextButton(onPressed: onAction, child: Text(actionLabel!)),
            ],
          ],
        ),
      ),
    );
  }
}
