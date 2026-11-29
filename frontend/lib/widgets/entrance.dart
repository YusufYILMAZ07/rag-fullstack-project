import 'package:flutter/material.dart';

/// İçeriği aşağıdan yukarı, hafif gecikmeyle belirten kademeli giriş efekti.
///
/// Sayfa yüklenince tek ve düzenli bir hareket oluşturmak için bölümlere sırayla
/// ([order]) uygulanır. Dağınık mikro-animasyonlar yerine tek bir orkestra.
class Entrance extends StatefulWidget {
  const Entrance({
    super.key,
    required this.child,
    this.order = 0,
    this.offset = 14,
  });

  final Widget child;
  final int order;
  final double offset;

  @override
  State<Entrance> createState() => _EntranceState();
}

class _EntranceState extends State<Entrance> with SingleTickerProviderStateMixin {
  late final AnimationController _controller;
  late final Animation<double> _fade;
  late final Animation<Offset> _slide;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 520),
    );

    final curve = CurvedAnimation(parent: _controller, curve: Curves.easeOutCubic);
    _fade = curve;
    _slide = Tween<Offset>(
      begin: Offset(0, widget.offset / 100),
      end: Offset.zero,
    ).animate(curve);

    // Her bölüm bir öncekinden ~85ms sonra başlar; toplam hareket akıcı kalır.
    Future<void>.delayed(Duration(milliseconds: 60 + widget.order * 85), () {
      if (mounted) {
        _controller.forward();
      }
    });
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: _fade,
      child: SlideTransition(position: _slide, child: widget.child),
    );
  }
}
