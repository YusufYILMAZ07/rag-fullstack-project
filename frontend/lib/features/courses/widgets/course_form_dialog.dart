import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_exception.dart';
import '../../../data/models.dart';
import '../../../providers/app_providers.dart';

/// Yeni ders oluşturma / mevcut dersi düzenleme diyaloğu.
Future<bool?> showCourseFormDialog(
  BuildContext context, {
  Course? course,
}) => showDialog<bool>(
  context: context,
  builder: (_) => CourseFormDialog(course: course),
);

class CourseFormDialog extends ConsumerStatefulWidget {
  const CourseFormDialog({super.key, this.course});

  final Course? course;

  @override
  ConsumerState<CourseFormDialog> createState() => _CourseFormDialogState();
}

class _CourseFormDialogState extends ConsumerState<CourseFormDialog> {
  late final TextEditingController _name;
  late final TextEditingController _description;
  String? _error;
  bool _saving = false;

  bool get _isEdit => widget.course != null;

  @override
  void initState() {
    super.initState();
    _name = TextEditingController(text: widget.course?.name ?? '');
    _description = TextEditingController(
      text: widget.course?.description ?? '',
    );
  }

  @override
  void dispose() {
    _name.dispose();
    _description.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final name = _name.text.trim();
    if (name.isEmpty) {
      setState(() => _error = 'Ders adı boş olamaz.');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final repository = ref.read(courseRepositoryProvider);
      if (_isEdit) {
        await repository.update(
          widget.course!,
          name: name,
          description: _description.text.trim(),
        );
      } else {
        await repository.create(
          name: name,
          description: _description.text.trim(),
        );
      }
      if (!mounted) {
        return;
      }
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _error = error.message);
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(_isEdit ? 'Dersi Düzenle' : 'Yeni Ders'),
      content: SizedBox(
        width: 440,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: _name,
              enabled: !_saving,
              textInputAction: TextInputAction.next,
              decoration: const InputDecoration(
                labelText: 'Ders adı',
                hintText: 'Örn. Lineer Cebir',
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _description,
              enabled: !_saving,
              minLines: 2,
              maxLines: 4,
              decoration: const InputDecoration(
                labelText: 'Açıklama (isteğe bağlı)',
                hintText: 'Ders içeriği, sınav tarihi…',
              ),
            ),
            if (_error != null) ...[
              const SizedBox(height: 12),
              Text(
                _error!,
                style: TextStyle(
                  color: Theme.of(context).colorScheme.error,
                  fontSize: 13,
                ),
              ),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('Vazgeç'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox.square(
                  dimension: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : Text(_isEdit ? 'Kaydet' : 'Oluştur'),
        ),
      ],
    );
  }
}
