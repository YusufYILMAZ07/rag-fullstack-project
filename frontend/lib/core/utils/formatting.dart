import 'package:intl/intl.dart';

/// Tarih/sayı biçimlendirme yardımcıları (tr_TR).
String formatDateTime(DateTime? value) {
  if (value == null) {
    return '—';
  }
  return DateFormat('d MMM yyyy, HH:mm', 'tr_TR').format(value.toLocal());
}

String formatDate(DateTime? value) {
  if (value == null) {
    return '—';
  }
  return DateFormat('d MMM yyyy', 'tr_TR').format(value.toLocal());
}

/// `az önce`, `12 dk önce`, `3 sa önce`, `dün`, ardından tarih.
String formatRelative(DateTime? value) {
  if (value == null) {
    return '—';
  }
  final moment = value.toLocal();
  final diff = DateTime.now().difference(moment);
  if (diff.inSeconds < 60) {
    return 'az önce';
  }
  if (diff.inMinutes < 60) {
    return '${diff.inMinutes} dk önce';
  }
  if (diff.inHours < 24) {
    return '${diff.inHours} sa önce';
  }
  if (diff.inDays == 1) {
    return 'dün';
  }
  if (diff.inDays < 7) {
    return '${diff.inDays} gün önce';
  }
  return formatDate(moment);
}

String formatCount(int value) => NumberFormat.decimalPattern('tr_TR').format(value);
