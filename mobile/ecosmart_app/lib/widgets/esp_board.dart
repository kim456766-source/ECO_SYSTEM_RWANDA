import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../models/bin.dart';

/// Thresholds used by the ESP32 firmware and the backend.
const double kAlmostFullPercent = 80;
const double kFullPercent = 95;

enum EspState { green, orange, red, off }

/// Same rule as the LEDs on the real / Wokwi ESP32 board.
/// LED level: fill (volume) or weight utilisation, whichever is higher (same rule as the backend).
double ledLevel(double fill, double weightUtilization) => fill > weightUtilization ? fill : weightUtilization;

EspState espState(double fill, bool online) {
  if (!online) return EspState.off;
  if (fill >= kFullPercent) return EspState.red;
  if (fill >= kAlmostFullPercent) return EspState.orange;
  return EspState.green;
}

const _ledColors = {
  EspState.green: Color(0xFF22C55E),
  EspState.orange: Color(0xFFF59E0B),
  EspState.red: Color(0xFFEF4444),
  EspState.off: Color(0xFF94A3B8),
};

String espStateLabel(EspState s) => switch (s) {
      EspState.green => 'normal',
      EspState.orange => 'almost full',
      EspState.red => 'full',
      EspState.off => 'sensor offline',
    };

/// The three LEDs of the bin's ESP32 (green < 80 %, orange 80–94 %, red ≥ 95 % blinking,
/// all off when the sensor is offline), driven by the latest reading. Used on the householder
/// and main-bin-manager screens, which show only the readings and these LEDs.
class EspLeds extends StatefulWidget {
  const EspLeds({super.key, required this.bin});

  final Bin bin;

  @override
  State<EspLeds> createState() => _EspLedsState();
}

class _EspLedsState extends State<EspLeds> with SingleTickerProviderStateMixin {
  late final AnimationController _blink = AnimationController(vsync: this, duration: const Duration(milliseconds: 1000))..repeat();

  @override
  void dispose() {
    _blink.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final b = widget.bin;
    final state = espState(ledLevel(b.fillPercent, b.weightUtilization), b.deviceStatus == 'ONLINE');
    final still = MediaQuery.of(context).disableAnimations;
    Widget led(EspState which) {
      final on = state == which;
      final c = _ledColors[which]!;
      return AnimatedBuilder(
        animation: _blink,
        builder: (context, _) {
          final dim = on && which == EspState.red && !still && _blink.value > 0.5;
          return Container(
            width: 16,
            height: 16,
            margin: const EdgeInsets.symmetric(horizontal: 3),
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: c.withValues(alpha: on ? (dim ? 0.35 : 1) : 0.2),
              boxShadow: on && !dim ? [BoxShadow(color: c.withValues(alpha: 0.7), blurRadius: 8, spreadRadius: 1)] : null,
            ),
          );
        },
      );
    }

    final label = switch (state) {
      EspState.green => 'Normal',
      EspState.orange => 'Almost full',
      EspState.red => 'Full',
      EspState.off => 'Sensor offline',
    };
    return Semantics(
      label: 'Bin LEDs: $label',
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 5),
          decoration: BoxDecoration(color: const Color(0xFF1F2933), borderRadius: BorderRadius.circular(14)),
          child: Row(mainAxisSize: MainAxisSize.min, children: [led(EspState.green), led(EspState.orange), led(EspState.red)]),
        ),
        const SizedBox(width: 10),
        Text(label, style: TextStyle(fontWeight: FontWeight.w700, color: state == EspState.off ? const Color(0xFF64748B) : _ledColors[state])),
      ]),
    );
  }
}

/// Live drawing of a bin's ESP32 node: bin with the ultrasonic sensor, ESP32 board with the
/// three LEDs (red blinks when the bin is full), Wi-Fi, weight and, for perishable bins, the
/// DHT22 temperature sensor. Driven by the bin's latest readings.
class EspBoard extends StatefulWidget {
  const EspBoard({super.key, required this.bin});

  final Bin bin;

  @override
  State<EspBoard> createState() => _EspBoardState();
}

class _EspBoardState extends State<EspBoard> with SingleTickerProviderStateMixin {
  late final AnimationController _anim = AnimationController(vsync: this, duration: const Duration(milliseconds: 1200))..repeat();

  @override
  void dispose() {
    _anim.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final b = widget.bin;
    final online = b.deviceStatus == 'ONLINE';
    final state = espState(ledLevel(b.fillPercent, b.weightUtilization), online);
    final still = MediaQuery.of(context).disableAnimations;
    return Semantics(
      label: 'ESP32 node ${b.deviceId ?? ''}: ${b.fillPercent.toStringAsFixed(0)} percent full, ${espStateLabel(state)}',
      child: AspectRatio(
        aspectRatio: 330 / 200,
        child: AnimatedBuilder(
          animation: _anim,
          builder: (context, _) => CustomPaint(
            painter: _EspBoardPainter(bin: b, online: online, state: state, t: still ? 0.25 : _anim.value),
          ),
        ),
      ),
    );
  }
}

class _EspBoardPainter extends CustomPainter {
  _EspBoardPainter({required this.bin, required this.online, required this.state, required this.t});

  final Bin bin;
  final bool online;
  final EspState state;
  final double t; // 0..1 animation phase

  void _text(Canvas c, String s, double x, double y, double size, Color color, {bool bold = false, bool center = false}) {
    final tp = TextPainter(
      text: TextSpan(text: s, style: TextStyle(fontSize: size, color: color, fontWeight: bold ? FontWeight.w700 : FontWeight.w400)),
      textDirection: TextDirection.ltr,
    )..layout();
    // (x, y) is the text baseline, like the SVG version
    tp.paint(c, Offset(center ? x - tp.width / 2 : x, y - size * 0.95));
  }

  RRect _rr(double x, double y, double w, double h, double r) => RRect.fromRectAndRadius(Rect.fromLTWH(x, y, w, h), Radius.circular(r));

  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 330, size.height / 200);
    final fill = bin.fillPercent.clamp(0, 100).toDouble();
    final height = bin.heightCm > 0 ? bin.heightCm : 150.0;
    final color = _ledColors[state]!;
    final p = Paint();

    // ---- bin with the ultrasonic sensor in the lid
    canvas.drawRRect(_rr(10, 34, 84, 9, 2), p..color = const Color(0xFF475569));
    canvas.drawRRect(_rr(31, 20, 42, 14, 2), p..color = const Color(0xFF2563EB));
    p.color = const Color(0xFFCBD5E1);
    canvas.drawCircle(const Offset(42, 27), 5, p);
    canvas.drawCircle(const Offset(62, 27), 5, p);
    canvas.drawRRect(_rr(16, 46, 72, 118, 4), p..color = const Color(0xFFF1F5F9));
    canvas.drawRRect(_rr(16, 46, 72, 118, 4), Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2
      ..color = const Color(0xFF64748B));
    final level = 118 * fill / 100;
    final surface = 46 + 118 - level;
    if (level > 2) canvas.drawRRect(_rr(18, surface, 68, level - 2, 2), Paint()..color = color.withValues(alpha: 0.85));
    if (online) {
      final dash = Paint()
        ..color = const Color(0xFF2563EB)
        ..strokeWidth = 1.5;
      for (double y = 34; y < math.max(surface, 44) - 1; y += 6) {
        canvas.drawLine(Offset(52, y), Offset(52, math.min(y + 3, math.max(surface, 44))), dash);
      }
      final distance = (height * (1 - fill / 100)).round();
      _text(canvas, '$distance cm', 56, ((34 + surface) / 2).clamp(56, 150).toDouble(), 10, const Color(0xFF1E3A8A));
    }
    _text(canvas, 'bin ${height.toStringAsFixed(0)} cm', 52, 180, 10, const Color(0xFF64748B), center: true);
    _text(canvas, online ? '${fill.toStringAsFixed(0)} %' : '—', 52, 194, 11, color, bold: true, center: true);

    // ---- wires
    final wire = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2;
    canvas.drawPath(Path()
      ..moveTo(73, 27)
      ..lineTo(108, 27)
      ..lineTo(108, 60)
      ..lineTo(122, 60), wire..color = const Color(0xFF7C3AED));
    canvas.drawLine(const Offset(94, 150), const Offset(122, 150), wire..color = const Color(0xFF0EA5E9));

    // ---- ESP32 board
    canvas.drawRRect(_rr(122, 22, 200, 150, 10), Paint()..color = const Color(0xFF0F172A));
    canvas.drawRRect(_rr(122, 22, 200, 150, 10), Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2
      ..color = const Color(0xFF334155));
    _text(canvas, bin.deviceId ?? 'ESP32', 134, 42, 11, const Color(0xFFE2E8F0), bold: true);
    final wifi = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2
      ..strokeCap = StrokeCap.round
      ..color = online ? const Color(0xFF22C55E) : const Color(0xFF64748B);
    canvas.drawArc(Rect.fromCircle(center: const Offset(268, 41), radius: 9), math.pi * 1.2, math.pi * 0.6, false, wifi);
    canvas.drawArc(Rect.fromCircle(center: const Offset(268, 41), radius: 5), math.pi * 1.2, math.pi * 0.6, false, wifi);
    canvas.drawCircle(const Offset(268, 41), 1.8, Paint()..color = wifi.color);
    canvas.drawRRect(_rr(214, 56, 62, 46, 4), Paint()..color = const Color(0xFFCBD5E1));
    _text(canvas, 'ESP32', 245, 84, 12, const Color(0xFF334155), bold: true, center: true);

    // ---- LEDs (same rule as the firmware)
    void led(EspState which, double cy, String label) {
      final on = state == which;
      final c = _ledColors[which]!;
      final blinkOff = on && which == EspState.red && t > 0.5;
      if (on && !blinkOff) {
        canvas.drawCircle(Offset(146, cy), 11, Paint()
          ..color = c.withValues(alpha: 0.45)
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 4));
      }
      canvas.drawCircle(Offset(146, cy), 7, Paint()..color = c.withValues(alpha: on ? (blinkOff ? 0.3 : 1) : 0.18));
      _text(canvas, label, 158, cy + 4, 10, const Color(0xFFCBD5E1));
    }

    led(EspState.green, 66, 'OK');
    led(EspState.orange, 92, '≥80%');
    led(EspState.red, 118, 'FULL');

    _text(canvas, '⚖ ${bin.weightKg.toStringAsFixed(1)} kg', 134, 162, 10, const Color(0xFFCBD5E1));

    // ---- DHT22 temperature sensor (perishable bins)
    if (bin.isPerishable) {
      canvas.drawRRect(_rr(214, 114, 40, 44, 3), Paint()..color = const Color(0xFFF8FAFC));
      final grid = Paint()..color = const Color(0xFFCBD5E1);
      for (var i = 0; i < 4; i++) {
        canvas.drawLine(Offset(219, 121.0 + i * 7), Offset(249, 121.0 + i * 7), grid);
      }
      _text(canvas, 'DHT22', 234, 153, 8, const Color(0xFF475569), center: true);
      _text(canvas, bin.temperature == null ? '—' : '${bin.temperature!.toStringAsFixed(0)}°C', 262, 140, 11, const Color(0xFFFBBF24));
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _EspBoardPainter old) =>
      old.t != t || old.state != state || old.online != online || old.bin != bin;
}


/// "Collector: collector2 (Name) · CR-000089" while the bin has an open collection request
/// (truck driver for main bins). Nothing when there is no open request.
class AssigneeLine extends StatelessWidget {
  final Bin bin;
  const AssigneeLine({super.key, required this.bin});

  @override
  Widget build(BuildContext context) {
    final r = bin.openRequest;
    if (r == null) return const SizedBox.shrink();
    final role = (r['role'] as String?) ?? (bin.isMain ? 'Driver' : 'Collector');
    final user = r['assignee_username'] as String?;
    final name = r['assignee_name'] as String?;
    final code = (r['code'] as String?) ?? '';
    final text = user == null
        ? 'Waiting for a ${role.toLowerCase()} · $code'
        : '$role: $user${name != null && name != user ? ' ($name)' : ''} · $code';
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(Icons.badge_outlined, size: 16, color: user == null ? Colors.red : null),
        const SizedBox(width: 6),
        Flexible(child: Text(text, textAlign: TextAlign.center,
            style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: user == null ? Colors.red : null))),
      ]),
    );
  }
}
