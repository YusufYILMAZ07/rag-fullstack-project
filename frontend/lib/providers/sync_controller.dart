import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/network/api_exception.dart';
import '../data/models.dart';
import '../data/remote/api_client.dart';
import 'app_providers.dart';

/// Çevrimiçi/çevrimdışı durumu, sağlık raporu ve bekleyen tekrar senkronu.
class SyncState {
  const SyncState({
    this.online = false,
    this.checking = false,
    this.syncing = false,
    this.health,
    this.lastCheckedAt,
    this.syncedReviews = 0,
    this.error,
  });

  final bool online;
  final bool checking;
  final bool syncing;
  final HealthStatus? health;
  final DateTime? lastCheckedAt;
  final int syncedReviews;
  final String? error;

  bool get isFirstCheck => lastCheckedAt == null;
}

/// `GET /health/live` yoklaması + çevrimdışı flashcard kuyruğunun otomatik
/// senkronizasyonu.
class SyncController extends Notifier<SyncState> {
  static const Duration pollInterval = Duration(seconds: 20);

  Timer? _timer;
  bool _busy = false;

  @override
  SyncState build() {
    _timer = Timer.periodic(pollInterval, (_) => refresh());
    ref.onDispose(() => _timer?.cancel());
    ref.listen<ApiClient>(apiClientProvider, (previous, next) {
      if (previous != next) {
        refresh();
      }
    });
    Future<void>.microtask(refresh);
    return const SyncState();
  }

  /// Sağlık yoklaması yapar; çevrimdışından çevrimiçine geçişte kuyruğu boşaltır.
  Future<void> refresh({bool fetchHealth = true}) async {
    if (_busy) {
      return;
    }
    _busy = true;
    _emit(checking: true, clearError: true);
    try {
      final api = ref.read(apiClientProvider);
      final alive = await api.isAlive();
      if (!alive) {
        _emit(
          online: false,
          checking: false,
          lastCheckedAt: DateTime.now(),
        );
        return;
      }
      var health = state.health;
      if (fetchHealth || health == null) {
        try {
          health = await api.health();
        } on ApiException {
          // Ayrıntılı rapor alınamasa da bağlantı canlı kabul edilir.
        }
      }
      final wasOffline = !state.online;
      _emit(
        online: true,
        checking: false,
        health: health,
        lastCheckedAt: DateTime.now(),
        clearError: true,
      );
      if (wasOffline) {
        ref.invalidate(healthProvider);
        await syncPendingReviews();
      }
    } finally {
      _busy = false;
    }
  }

  /// Bekleyen SM-2 puanlarını `POST /api/flashcards/{id}/review` ile gönderir.
  Future<int> syncPendingReviews() async {
    if (state.syncing) {
      return 0;
    }
    _emit(syncing: true);
    try {
      final synced = await ref.read(studyRepositoryProvider).syncPending();
      _emit(
        syncing: false,
        syncedReviews: synced,
        lastCheckedAt: DateTime.now(),
      );
      return synced;
    } on Object {
      _emit(syncing: false);
      return 0;
    }
  }

  void _emit({
    bool? online,
    bool? checking,
    bool? syncing,
    HealthStatus? health,
    DateTime? lastCheckedAt,
    int? syncedReviews,
    String? error,
    bool clearError = false,
  }) {
    state = SyncState(
      online: online ?? state.online,
      checking: checking ?? state.checking,
      syncing: syncing ?? state.syncing,
      health: health ?? state.health,
      lastCheckedAt: lastCheckedAt ?? state.lastCheckedAt,
      syncedReviews: syncedReviews ?? state.syncedReviews,
      error: clearError ? null : (error ?? state.error),
    );
  }
}

final syncControllerProvider = NotifierProvider<SyncController, SyncState>(
  SyncController.new,
);
