import 'package:file_picker/file_picker.dart';

import '../../data/models.dart';

/// Masaüstünde (macOS) yerel "Kaydet" diyaloğu, mobilde sistem dosya seçicisi.
///
/// `FilePicker.saveFile` baytları doğrudan yazar; dönen yol `null` ise
/// kullanıcı iptal etmiştir.
Future<String?> saveExportFile(ExportFile file) async {
  final dot = file.filename.lastIndexOf('.');
  final extension = dot == -1 ? null : file.filename.substring(dot + 1);
  return FilePicker.saveFile(
    dialogTitle: 'Dışa aktar',
    fileName: file.filename,
    bytes: file.bytes,
    type: extension == null ? FileType.any : FileType.custom,
    allowedExtensions: extension == null ? null : [extension],
  );
}
