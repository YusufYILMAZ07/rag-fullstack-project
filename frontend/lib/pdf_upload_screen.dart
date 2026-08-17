import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import 'api_service.dart';
import 'app_config.dart';
import 'study_notes_screen.dart';
import 'theme/app_theme.dart';
import 'widgets/app_scaffold.dart';
import 'widgets/entrance.dart';

class PDFUploadScreen extends StatefulWidget {
  const PDFUploadScreen({super.key});

  @override
  State<PDFUploadScreen> createState() => _PDFUploadScreenState();
}

class _PDFUploadScreenState extends State<PDFUploadScreen> {
  final GlobalKey<FormState> _formKey = GlobalKey<FormState>();
  final TextEditingController _courseNameController = TextEditingController(
    text: 'Ayrık Matematik',
  );
  final TextEditingController _studyFocusController = TextEditingController(
    text:
        'Tanımlar, formüller, örnek sorular ve sınavda çıkma ihtimali yüksek konular',
  );

  PlatformFile? _selectedFile;
  bool _isUploading = false;
  String? _lastUploadedCourse;

  @override
  void dispose() {
    _courseNameController.dispose();
    _studyFocusController.dispose();
    super.dispose();
  }

  Future<void> _pickPdf() async {
    final result = await FilePicker.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['pdf'],
      withData: true,
    );

    if (result == null || result.files.isEmpty) {
      return;
    }

    final file = result.files.single;
    if (!file.name.toLowerCase().endsWith('.pdf')) {
      _showSnackBar('Lütfen yalnızca PDF dosyası seçin.', isError: true);
      return;
    }

    setState(() {
      _selectedFile = file;
      _lastUploadedCourse = null;
    });
  }

  Future<void> _uploadPdf() async {
    if (_isUploading) {
      return;
    }
    if (!_formKey.currentState!.validate()) {
      return;
    }

    final file = _selectedFile;
    if (file == null) {
      _showSnackBar('Lütfen önce bir PDF dosyası seçin.', isError: true);
      return;
    }

    final courseName = _courseNameController.text.trim();

    setState(() {
      _isUploading = true;
      _lastUploadedCourse = null;
    });

    try {
      await ApiService.uploadPdf(
        file: file,
        courseName: courseName,
        studyFocus: _studyFocusController.text.trim(),
      );

      if (!mounted) {
        return;
      }
      setState(() {
        _lastUploadedCourse = courseName;
      });
    } on TimeoutException {
      if (!mounted) return;
      _showSnackBar(
        'İstek zaman aşımına uğradı. Backend (${AppConfig.baseUrl}) çalışıyor mu?',
        isError: true,
      );
    } on ApiException catch (error) {
      if (!mounted) return;
      _showSnackBar('Yükleme başarısız: ${error.message}', isError: true);
    } catch (error) {
      if (!mounted) return;
      final text = error.toString();
      final friendly =
          text.contains('Failed to fetch') ||
              text.contains('Connection refused') ||
              text.contains('SocketException') ||
              text.contains('ClientException')
          ? 'Backend adresine (${AppConfig.baseUrl}) ulaşılamadı. Sunucunun çalıştığını ve .env dosyasındaki API_BASE_URL değerini kontrol edin.'
          : 'Yükleme sırasında hata oluştu: $text';
      _showSnackBar(friendly, isError: true);
    } finally {
      if (mounted) {
        setState(() {
          _isUploading = false;
        });
      }
    }
  }

  void _openStudyNotes(String courseName) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => StudyNotesScreen(courseName: courseName),
      ),
    );
  }

  void _showSnackBar(String message, {bool isError = false}) {
    final scheme = Theme.of(context).colorScheme;
    ScaffoldMessenger.of(context)
      ..clearSnackBars()
      ..showSnackBar(
        SnackBar(
          content: Text(message),
          backgroundColor: isError ? scheme.error : scheme.primary,
        ),
      );
  }

  String _formatFileSize(int bytes) {
    if (bytes < 1024) return '$bytes B';
    final kb = bytes / 1024;
    if (kb < 1024) return '${kb.toStringAsFixed(1)} KB';
    return '${(kb / 1024).toStringAsFixed(1)} MB';
  }

  @override
  Widget build(BuildContext context) {
    return AppScaffold(
      child: LayoutBuilder(
        builder: (context, constraints) {
          final horizontalPad = constraints.maxWidth >= 900 ? AppSpacing.xl : AppSpacing.md;
          return SingleChildScrollView(
            padding: EdgeInsets.fromLTRB(horizontalPad, AppSpacing.lg, horizontalPad, AppSpacing.xl),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 720),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Entrance(order: 0, child: _Hero()),
                    const SizedBox(height: AppSpacing.lg),
                    Entrance(order: 1, child: _buildForm(context)),
                  ],
                ),
              ),
            ),
          );
        },
      ),
    );
  }

  Widget _buildForm(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.lg),
        child: Form(
          key: _formKey,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _FieldLabel(index: '01', label: 'Ders adı', icon: Icons.class_outlined),
              const SizedBox(height: 10),
              TextFormField(
                controller: _courseNameController,
                textInputAction: TextInputAction.next,
                decoration: const InputDecoration(hintText: 'Örn. Görsel Programlama'),
                validator: (value) =>
                    (value == null || value.trim().isEmpty) ? 'Ders adı boş olamaz.' : null,
              ),
              const SizedBox(height: AppSpacing.md),
              _FieldLabel(index: '02', label: 'Odak alanı', icon: Icons.center_focus_strong_outlined),
              const SizedBox(height: 10),
              TextFormField(
                controller: _studyFocusController,
                maxLines: 3,
                textInputAction: TextInputAction.newline,
                decoration: const InputDecoration(
                  hintText: 'Özet, tanımlar, formüller, çıkabilecek soru tipleri',
                  helperText: 'Sınav notları üretilirken bu öncelikler dikkate alınır.',
                ),
                validator: (value) =>
                    (value == null || value.trim().isEmpty) ? 'Odak alanı boş olamaz.' : null,
              ),
              const SizedBox(height: AppSpacing.md),
              _FieldLabel(index: '03', label: 'Belge', icon: Icons.picture_as_pdf_outlined),
              const SizedBox(height: 10),
              _DropZone(
                file: _selectedFile,
                enabled: !_isUploading,
                onTap: _pickPdf,
                fileSizeLabel: _selectedFile == null ? null : _formatFileSize(_selectedFile!.size),
              ),
              const SizedBox(height: AppSpacing.md),
              if (_lastUploadedCourse != null) ...[
                _UploadSuccess(
                  courseName: _lastUploadedCourse!,
                  onOpen: () => _openStudyNotes(_lastUploadedCourse!),
                ),
                const SizedBox(height: AppSpacing.md),
              ],
              SizedBox(
                height: 56,
                child: FilledButton.icon(
                  onPressed: _isUploading ? null : _uploadPdf,
                  icon: _isUploading
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2.2, color: Colors.white),
                        )
                      : const Icon(Icons.auto_awesome_rounded, size: 20),
                  label: Text(_isUploading ? 'İşleniyor…' : 'Yükle ve indeksle'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Hero extends StatelessWidget {
  const _Hero();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
          decoration: BoxDecoration(
            color: scheme.secondaryContainer,
            borderRadius: BorderRadius.circular(999),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.bolt_rounded, size: 15, color: scheme.secondary),
              const SizedBox(width: 6),
              Text(
                'PDF → RAG → SINAV REHBERİ',
                style: theme.textTheme.labelSmall?.copyWith(
                  color: scheme.onSecondaryContainer,
                  fontWeight: FontWeight.w600,
                  letterSpacing: 0.8,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 18),
        RichText(
          text: TextSpan(
            style: theme.textTheme.displayMedium,
            children: [
              const TextSpan(text: 'Ders notlarını\n'),
              TextSpan(
                text: 'akıllı bir çalışma rehberine',
                style: TextStyle(
                  fontStyle: FontStyle.italic,
                  color: scheme.primary,
                ),
              ),
              const TextSpan(text: ' dönüştür.'),
            ],
          ),
        ),
        const SizedBox(height: 14),
        ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 540),
          child: Text(
            'PDF’ini yükle; içerik yerel olarak vektör veritabanına işlensin. '
            'Ardından soldaki menüden dersi seçerek özetini ve sınav odak noktalarını al.',
            style: theme.textTheme.bodyLarge?.copyWith(color: scheme.onSurfaceVariant),
          ),
        ),
      ],
    );
  }
}

class _FieldLabel extends StatelessWidget {
  const _FieldLabel({required this.index, required this.label, required this.icon});

  final String index;
  final String label;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    return Row(
      children: [
        Text(
          index,
          style: theme.textTheme.labelMedium?.copyWith(
            fontFamily: AppTheme.displayFont,
            fontSize: 18,
            color: scheme.primary.withValues(alpha: 0.7),
            letterSpacing: 0,
          ),
        ),
        const SizedBox(width: 10),
        Icon(icon, size: 17, color: scheme.onSurfaceVariant),
        const SizedBox(width: 7),
        Text(
          label,
          style: theme.textTheme.titleSmall?.copyWith(letterSpacing: 0.1),
        ),
      ],
    );
  }
}

class _DropZone extends StatelessWidget {
  const _DropZone({
    required this.file,
    required this.enabled,
    required this.onTap,
    this.fileSizeLabel,
  });

  final PlatformFile? file;
  final bool enabled;
  final VoidCallback onTap;
  final String? fileSizeLabel;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final hasFile = file != null;

    return InkWell(
      onTap: enabled ? onTap : null,
      borderRadius: BorderRadius.circular(AppSpacing.radiusMd),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 200),
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 18),
        decoration: BoxDecoration(
          color: hasFile
              ? scheme.primaryContainer.withValues(alpha: 0.5)
              : scheme.surfaceContainerHighest.withValues(alpha: 0.35),
          borderRadius: BorderRadius.circular(AppSpacing.radiusMd),
          border: Border.all(
            color: hasFile ? scheme.primary.withValues(alpha: 0.45) : scheme.outline,
            width: hasFile ? 1.5 : 1.2,
          ),
        ),
        child: Row(
          children: [
            Container(
              width: 46,
              height: 46,
              decoration: BoxDecoration(
                color: hasFile ? scheme.primary : scheme.surface,
                borderRadius: BorderRadius.circular(12),
                border: hasFile ? null : Border.all(color: scheme.outlineVariant),
              ),
              child: Icon(
                hasFile ? Icons.description_rounded : Icons.upload_file_rounded,
                color: hasFile ? scheme.onPrimary : scheme.onSurfaceVariant,
                size: 22,
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    hasFile ? file!.name : 'PDF dosyası seç',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.titleSmall,
                  ),
                  const SizedBox(height: 2),
                  Text(
                    hasFile
                        ? '${fileSizeLabel ?? ''} · değiştirmek için dokun'
                        : 'Yalnızca .pdf · en fazla birkaç MB',
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
            ),
            Icon(
              hasFile ? Icons.check_circle_rounded : Icons.add_rounded,
              color: hasFile ? scheme.primary : scheme.onSurfaceVariant,
            ),
          ],
        ),
      ),
    );
  }
}

class _UploadSuccess extends StatelessWidget {
  const _UploadSuccess({required this.courseName, required this.onOpen});

  final String courseName;
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: scheme.primaryContainer.withValues(alpha: 0.55),
        borderRadius: BorderRadius.circular(AppSpacing.radiusMd),
        border: Border.all(color: scheme.primary.withValues(alpha: 0.35)),
      ),
      child: Row(
        children: [
          Icon(Icons.task_alt_rounded, color: scheme.primary),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('İndekslendi', style: theme.textTheme.titleSmall),
                Text(
                  '“$courseName” çalışmaya hazır.',
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          FilledButton(
            onPressed: onOpen,
            style: FilledButton.styleFrom(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            ),
            child: const Text('Notları aç'),
          ),
        ],
      ),
    );
  }
}
