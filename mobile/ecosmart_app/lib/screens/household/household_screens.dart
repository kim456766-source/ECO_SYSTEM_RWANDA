import 'package:fl_chart/fl_chart.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:provider/provider.dart';

import '../../core/formatters.dart';
import '../../core/theme.dart';
import '../../models/billing.dart';
import '../../models/bin.dart';
import '../../models/collection.dart';
import '../../providers/auth_provider.dart';
import '../../providers/billing_provider.dart';
import '../../services/repository.dart';
import '../../widgets/common.dart';
import '../../widgets/esp_board.dart';
import 'payment_screens.dart';
import 'registration_screens.dart';

const _sortingTips = [
  (Icons.eco, 'Perishable bin', 'Food scraps, fruit and vegetable peels, leaves and other organic waste go in the green perishable bin.'),
  (Icons.recycling, 'Non-perishable bin', 'Plastic bottles, paper, cans, glass and packaging go in the non-perishable bin. Rinse them first.'),
  (Icons.water_drop_outlined, 'Keep it dry', 'Drain liquids before throwing waste away: wet waste is heavier and smells sooner.'),
  (Icons.compress, 'Save space', 'Flatten boxes and crush bottles so your bin fills more slowly.'),
  (Icons.warning_amber_rounded, 'Hazardous waste', 'Batteries, medicine and chemicals do not belong in either bin. Ask your zone manager where to drop them.'),
];

/// Household home: greeting, payment status, both bins, quick actions, live collections, schedule, tips.
class HouseholdDashboard extends StatelessWidget {
  const HouseholdDashboard({super.key, this.onOpenPayments, this.onOpenHistory});
  final VoidCallback? onOpenPayments;
  final VoidCallback? onOpenHistory;

  @override
  Widget build(BuildContext context) {
    final repo = context.read<Repository>();
    final billingState = context.read<BillingState>();
    return AsyncView<Map<String, dynamic>>(
      load: () async {
        final d = await repo.dashboard();
        if (d['billing'] is Map) billingState.set(BillingSummary.fromJson((d['billing'] as Map).cast<String, dynamic>()));
        return d;
      },
      refreshEvery: const Duration(seconds: 15), // follows the collector live (assigned → on the way → collected)
      builder: (context, d, reload) {
        final user = context.watch<AuthProvider>().user;
        final billing = context.watch<BillingState>().summary;
        final household = (d['household'] as Map?)?.cast<String, dynamic>();
        final stats = (d['month_stats'] as Map?)?.cast<String, dynamic>() ?? {};
        final bins = ((d['bins'] as List?) ?? []).map((e) => Bin.fromJson(e as Map<String, dynamic>)).toList()
          ..sort((a, b) => b.wasteType.compareTo(a.wasteType));
        final open = ((d['open_requests'] as List?) ?? []).map((e) => CollectionRequest.fromJson(e as Map<String, dynamic>)).toList();
        // Collected in the last hours: the tracker shows its final "Collected" step, then the request is only in History.
        final justCollected =
            ((d['recent_collections'] as List?) ?? []).map((e) => CollectionRequest.fromJson(e as Map<String, dynamic>)).toList();
        final schedule = ((d['schedule'] as List?) ?? []).map((e) => Schedule.fromJson(e as Map<String, dynamic>)).toList()
          ..sort((a, b) => (a.nextOccurrence() ?? DateTime(2100)).compareTo(b.nextOccurrence() ?? DateTime(2100)));
        final next = schedule.isEmpty ? null : schedule.first.nextOccurrence();
        final firstName = (user?.fullName ?? '').split(' ').first;
        final tip = _sortingTips[DateTime.now().day % _sortingTips.length];

        Future<void> openBin(Bin b) async {
          await Navigator.push(context, MaterialPageRoute(builder: (_) => BinDetailScreen(binId: b.id)));
          reload();
        }

        return ListView(padding: const EdgeInsets.all(16), children: [
          HeroHeader(
            title: '${greeting()}${firstName.isEmpty ? '' : ', $firstName'}',
            subtitle: household == null ? 'Welcome to ECO SMART RWANDA' : '${household['name']} · ${household['code']}',
            trailing: const EcoLogo(size: 44, light: true),
            chips: [
              if (household != null) HeaderChip(Icons.location_on_outlined, household['zone'] as String? ?? ''),
              if ((household?['address'] as String?)?.isNotEmpty == true) HeaderChip(Icons.home_outlined, household!['address'] as String),
            ],
            bottom: Row(children: [
              HeaderStat('${stats['collections'] ?? 0}', 'Pickups this month'),
              const SizedBox(width: 8),
              HeaderStat(fmtKg(stats['weight_kg'] ?? 0), 'Collected'),
              const SizedBox(width: 8),
              HeaderStat(next == null ? '—' : DateFormat('EEE d').format(next), 'Next pickup'),
            ]),
          ),
          const SizedBox(height: 14),
          if (billing != null && billing.linked) _BillingCallout(billing: billing, onPay: onOpenPayments),
          SectionTitle('My bins', trailing: bins.isEmpty ? null : Text('${bins.length} bins', style: const TextStyle(color: EcoColors.muted))),
          if (bins.isEmpty && household == null)
            RegistrationStatusCard(registration: (d['registration'] as Map?)?.cast<String, dynamic>(), onChanged: reload)
          else if (bins.isEmpty)
            const Card(child: EmptyState(icon: Icons.home_work_outlined, title: 'No bins yet',
                message: 'Your household has no active bin. Please contact your zone manager.'))
          else
            Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              for (final b in bins.take(2)) ...[
                Expanded(child: _BinMini(bin: b, onTap: () => openBin(b))),
                if (b != bins.take(2).last) const SizedBox(width: 10),
              ],
            ]),
          const SectionTitle('Quick actions'),
          Row(children: [
            QuickAction(icon: Icons.add_task, label: 'Request pickup', onTap: () => _requestPickup(context, bins, reload)),
            const SizedBox(width: 8),
            QuickAction(
              icon: Icons.phone_android, label: 'Pay fee', color: EcoColors.info, onTap: onOpenPayments ?? () {},
              badge: billing != null && billing.needsAttention ? '!' : null,
            ),
            const SizedBox(width: 8),
            QuickAction(icon: Icons.report_problem_outlined, label: 'Report issue', color: EcoColors.warning, onTap: () async {
              await Navigator.push(context, MaterialPageRoute(builder: (_) => const NewComplaintScreen()));
            }),
            const SizedBox(width: 8),
            QuickAction(icon: Icons.calendar_month_outlined, label: 'Schedule', color: EcoColors.darkGreen, onTap: () {
              Navigator.push(context, MaterialPageRoute(builder: (_) => Scaffold(appBar: AppBar(title: const Text('Collection schedule')), body: const ScheduleScreen())));
            }),
          ]),
          if (open.isNotEmpty || justCollected.isNotEmpty) ...[
            SectionTitle(open.isEmpty ? 'Latest collection' : 'Collection in progress'),
            ...open.map((r) => _TrackCard(request: r)),
            ...justCollected.map((r) => _TrackCard(request: r, onOpenHistory: onOpenHistory)),
          ],
          const SectionTitle('Next collections'),
          if (schedule.isEmpty)
            const Card(child: ListTile(leading: Icon(Icons.event_busy, color: EcoColors.muted), title: Text('No schedule published for your zone yet.'),
                subtitle: Text('Full bins are still collected automatically.'))),
          ...schedule.take(3).map((s) {
            final when = s.nextOccurrence();
            return Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Card(
                child: ListTile(
                  leading: Container(
                    width: 48,
                    padding: const EdgeInsets.symmetric(vertical: 4),
                    decoration: BoxDecoration(color: EcoColors.softGreen, borderRadius: BorderRadius.circular(10)),
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Text(when == null ? '' : DateFormat('MMM').format(when).toUpperCase(), style: const TextStyle(fontSize: 10, color: EcoColors.darkGreen, fontWeight: FontWeight.w700)),
                      Text(when == null ? '—' : '${when.day}', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w900, color: EcoColors.darkGreen)),
                    ]),
                  ),
                  title: Text(s.weekday, style: const TextStyle(fontWeight: FontWeight.w700)),
                  subtitle: Text(s.window),
                  trailing: WasteChip(s.wasteType),
                ),
              ),
            );
          }),
          const SectionTitle('Sorting tip'),
          CalloutCard(color: EcoColors.green, icon: tip.$1, title: tip.$2, message: tip.$3),
          const SizedBox(height: 8),
        ]);
      },
    );
  }

  Future<void> _requestPickup(BuildContext context, List<Bin> bins, Future<void> Function() reload) async {
    final candidates = bins.where((b) => b.openRequest == null).toList();
    if (candidates.isEmpty) {
      showMessage(context, bins.isEmpty ? 'No bins linked to your account yet.' : 'A collection is already in progress for your bins.');
      return;
    }
    final chosen = await showModalBottomSheet<Bin>(
      context: context,
      showDragHandle: true,
      builder: (c) => SafeArea(
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Padding(padding: EdgeInsets.fromLTRB(20, 0, 20, 8), child: Text('Which bin should be emptied?', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800))),
          ...candidates.map((b) => ListTile(
                leading: Icon(b.isPerishable ? Icons.eco : Icons.recycling, color: b.isPerishable ? EcoColors.green : EcoColors.info),
                title: Text(b.wasteLabel),
                subtitle: Text('${fmtPct(b.fillPercent)} full · ${fmtKg(b.weightKg)}${b.fillPercent < 50 ? ' · must be at least 50% full' : ''}'),
                enabled: b.fillPercent >= 50,
                onTap: () => Navigator.pop(c, b),
              )),
          const SizedBox(height: 12),
        ]),
      ),
    );
    if (chosen == null || !context.mounted) return;
    await runAction(context, () => context.read<Repository>().requestPickup(chosen.id), success: 'Pickup requested. A collector will be assigned.');
    reload();
  }
}

class _BillingCallout extends StatelessWidget {
  const _BillingCallout({required this.billing, this.onPay});
  final BillingSummary billing;
  final VoidCallback? onPay;

  @override
  Widget build(BuildContext context) {
    final color = billingColor(billing.alert);
    final bill = billing.nextToPay;
    final message = switch (billing.alert) {
      BillingAlert.none => 'Thank you! Your fees are paid. Next bill: ${fmtRwf(billing.monthlyFee)}.',
      BillingAlert.due => '${fmtRwf(bill?.balance ?? billing.monthlyFee)} for ${bill?.periodLabel ?? 'this month'}, due by ${fmtDate(bill?.dueDate)}.',
      _ => billing.message,
    };
    return CalloutCard(
      color: color,
      icon: billingIcon(billing.alert),
      title: billing.alert == BillingAlert.due ? 'Monthly waste fee' : billing.title,
      message: message,
      action: billing.alert == BillingAlert.none ? null : 'Pay now',
      onAction: onPay,
    );
  }
}

class _BinMini extends StatelessWidget {
  const _BinMini({required this.bin, required this.onTap});
  final Bin bin;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final accent = bin.isPerishable ? EcoColors.green : EcoColors.info;
    return Card(
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Column(children: [
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            color: accent.withValues(alpha: 0.1),
            child: Row(children: [
              Icon(bin.isPerishable ? Icons.eco : Icons.recycling, size: 18, color: accent),
              const SizedBox(width: 6),
              Expanded(child: Text(bin.wasteLabel, style: TextStyle(fontWeight: FontWeight.w800, color: accent), overflow: TextOverflow.ellipsis)),
            ]),
          ),
          Padding(
            padding: const EdgeInsets.all(12),
            child: Column(children: [
              FillGauge(percent: bin.fillPercent, size: 104),
              const SizedBox(height: 6),
              Text(fmtKg(bin.weightKg), style: const TextStyle(fontWeight: FontWeight.w800)),
              Text('of ${fmtKg(bin.maxWeightKg)}', style: const TextStyle(fontSize: 11, color: EcoColors.muted)),
              const SizedBox(height: 8),
              StatusChip(bin.status, dense: true),
              const SizedBox(height: 4),
              Text(bin.deviceStatus == 'OFFLINE' ? 'Sensor offline' : 'Updated ${timeAgo(bin.lastReadingAt)}',
                  style: TextStyle(fontSize: 11, color: bin.deviceStatus == 'OFFLINE' ? EcoColors.danger : EcoColors.muted)),
            ]),
          ),
        ]),
      ),
    );
  }
}

/// Collection progress: requested → collector assigned → on the way → collected.
class _TrackCard extends StatelessWidget {
  const _TrackCard({required this.request, this.onOpenHistory});
  final CollectionRequest request;
  final VoidCallback? onOpenHistory;

  static const _steps = ['Requested', 'Assigned', 'On the way', 'Collected'];

  /// Collector confirmed: the bin was emptied (later steps – transfer, completion – are internal).
  bool get _done => const {'COLLECTED', 'TRANSFERRED', 'COMPLETED'}.contains(request.status);

  int get _step => switch (request.status) {
        'PENDING' => 0,
        'ASSIGNED' || 'ACCEPTED' => 1,
        'ON_THE_WAY' => 2,
        _ => 3,
      };

  String get _subtitle {
    if (_done) {
      final kg = request.record?['weight_kg'];
      return 'Collected ${fmtDateTime(request.collectedAt)}${request.collectorName != null ? ' by ${request.collectorName}' : ''}'
          '${kg != null ? ' · ${fmtKg(kg)}' : ''}. Your bin is empty again.';
    }
    return request.collectorName != null ? 'Collector: ${request.collectorName}' : 'Waiting for a collector to be assigned';
  }

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Icon(request.isPerishable ? Icons.eco : Icons.recycling, color: request.isPerishable ? EcoColors.green : EcoColors.info),
                const SizedBox(width: 8),
                Expanded(child: Text('${request.isPerishable ? 'Perishable' : 'Non-perishable'} pickup', style: const TextStyle(fontWeight: FontWeight.w800))),
                StatusChip(_done ? 'COLLECTED' : request.status, dense: true),
              ]),
              const SizedBox(height: 4),
              Text(_subtitle, style: TextStyle(color: _done ? EcoColors.darkGreen : EcoColors.muted, fontSize: 13)),
              const SizedBox(height: 14),
              Row(children: [
                for (var i = 0; i < _steps.length; i++) ...[
                  Column(children: [
                    CircleAvatar(
                      radius: 12,
                      backgroundColor: i <= _step ? EcoColors.green : const Color(0xFFE5E7EB),
                      child: Icon(i < _step || _done ? Icons.check : Icons.circle, size: i < _step || _done ? 14 : 8,
                          color: i <= _step ? Colors.white : EcoColors.gray),
                    ),
                    const SizedBox(height: 4),
                    Text(_steps[i], style: TextStyle(fontSize: 10, fontWeight: i == _step ? FontWeight.w800 : FontWeight.w500,
                        color: i <= _step ? EcoColors.text : EcoColors.muted)),
                  ]),
                  if (i < _steps.length - 1)
                    Expanded(child: Container(height: 3, margin: const EdgeInsets.only(bottom: 16), color: i < _step ? EcoColors.green : const Color(0xFFE5E7EB))),
                ],
              ]),
              if (!_done && request.deadline != null)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text('Expected by ${fmtDateTime(request.deadline)}', style: const TextStyle(fontSize: 12, color: EcoColors.muted)),
                ),
              if (_done && onOpenHistory != null)
                Align(
                  alignment: Alignment.centerRight,
                  child: TextButton.icon(onPressed: onOpenHistory, icon: const Icon(Icons.history, size: 18), label: const Text('Collection history')),
                ),
            ]),
          ),
        ),
      );
}

class BinDetailScreen extends StatefulWidget {
  const BinDetailScreen({super.key, required this.binId});
  final int binId;

  @override
  State<BinDetailScreen> createState() => _BinDetailScreenState();
}

class _BinDetailScreenState extends State<BinDetailScreen> {
  int _days = 7;

  Future<(Bin, List<Reading>)> _load() async {
    final repo = context.read<Repository>();
    final results = await Future.wait([repo.bin(widget.binId), repo.readings(widget.binId, days: _days)]);
    return (results[0] as Bin, results[1] as List<Reading>);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Bin details')),
        body: AsyncView<(Bin, List<Reading>)>(
          key: ValueKey(_days),
          load: _load,
          refreshEvery: const Duration(seconds: 5), // the LEDs follow the sensor readings (ESP32 every 5 s)
          builder: (context, data, reload) {
            final (bin, readings) = data;
            final valid = readings.where((r) => r.valid && r.recordedAt != null && r.fillPercent != null).toList().reversed.toList();
            final canRequest = !bin.isMain && bin.openRequest == null && bin.fillPercent >= 50;
            return ListView(padding: const EdgeInsets.all(16), children: [
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(20),
                  child: Column(children: [
                    Row(children: [WasteChip(bin.wasteType), const Spacer(), StatusChip(bin.status)]),
                    const SizedBox(height: 12),
                    FillGauge(percent: bin.fillPercent, size: 170),
                    if (bin.deviceId != null) ...[
                      const SizedBox(height: 12),
                      EspLeds(bin: bin), // the bin's ESP32 LEDs, following the latest reading
                    ],
                    AssigneeLine(bin: bin), // who collects it while a request is open
                    const SizedBox(height: 12),
                    Text(bin.code, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 18)),
                    const SizedBox(height: 16),
                    Row(children: [
                      _metric('Weight', fmtKg(bin.weightKg)),
                      _metric('Capacity', fmtKg(bin.maxWeightKg)),
                      _metric('Weight used', fmtPct(bin.weightUtilization)),
                      if (bin.temperature != null) _metric('Temp.', '${bin.temperature!.toStringAsFixed(0)} °C'),
                    ]),
                    const SizedBox(height: 12),
                    Text('Last reading ${timeAgo(bin.lastReadingAt)} · last collected ${fmtDate(bin.lastCollectedAt)}',
                        style: const TextStyle(color: EcoColors.muted, fontSize: 12)),
                    if (bin.deviceStatus == 'OFFLINE')
                      const Padding(padding: EdgeInsets.only(top: 8), child: Text('Sensor offline – values may be out of date', style: TextStyle(color: EcoColors.danger))),
                  ]),
                ),
              ),
              if (bin.openRequest != null)
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: Card(child: ListTile(leading: const Icon(Icons.local_shipping_outlined, color: EcoColors.info),
                      title: Text('Collection ${bin.openRequest!['code']}'), trailing: StatusChip(bin.openRequest!['status'] as String?, dense: true))),
                ),
              if (canRequest)
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: OutlinedButton.icon(
                    icon: const Icon(Icons.add_task),
                    label: const Text('Request a pickup'),
                    onPressed: () async {
                      if (await confirm(context, 'Request a pickup?', 'A collector will be assigned to empty this bin.', ok: 'Request')) {
                        if (!context.mounted) return;
                        await runAction(context, () => context.read<Repository>().requestPickup(bin.id), success: 'Pickup requested');
                        reload();
                      }
                    },
                  ),
                ),
              SectionTitle('Fill level history', trailing: SegmentedButton<int>(
                segments: const [ButtonSegment(value: 1, label: Text('24h')), ButtonSegment(value: 7, label: Text('7d')), ButtonSegment(value: 30, label: Text('30d'))],
                selected: {_days},
                showSelectedIcon: false,
                onSelectionChanged: (s) => setState(() => _days = s.first),
              )),
              Card(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(8, 20, 20, 8),
                  child: SizedBox(
                    height: 220,
                    child: valid.length < 2
                        ? const Center(child: Text('Not enough readings for a chart yet', style: TextStyle(color: EcoColors.muted)))
                        : LineChart(LineChartData(
                            minY: 0,
                            maxY: 100,
                            gridData: const FlGridData(drawVerticalLine: false),
                            titlesData: FlTitlesData(
                              topTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
                              rightTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
                              bottomTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
                              leftTitles: AxisTitles(sideTitles: SideTitles(showTitles: true, reservedSize: 36, interval: 25,
                                  getTitlesWidget: (v, _) => Text('${v.toInt()}%', style: const TextStyle(fontSize: 10)))),
                            ),
                            borderData: FlBorderData(show: false),
                            lineBarsData: [
                              LineChartBarData(
                                spots: [for (var i = 0; i < valid.length; i++) FlSpot(i.toDouble(), valid[i].fillPercent!)],
                                isCurved: true,
                                color: EcoColors.green,
                                barWidth: 3,
                                dotData: const FlDotData(show: false),
                                belowBarData: BarAreaData(show: true, color: EcoColors.green.withValues(alpha: 0.12)),
                              ),
                            ],
                          )),
                  ),
                ),
              ),
              const SectionTitle('Latest readings'),
              ...readings.take(10).map((r) => ListTile(
                    dense: true,
                    title: Text('${fmtPct(r.fillPercent)} · ${fmtKg(r.weightKg)}'),
                    subtitle: Text(fmtDateTime(r.recordedAt)),
                    trailing: r.valid ? null : StatusChip(r.disposition, dense: true),
                  )),
            ]);
          },
        ),
      );

  Widget _metric(String label, String value) => Expanded(
        child: Column(children: [
          Text(value, style: const TextStyle(fontWeight: FontWeight.w800)),
          Text(label, style: const TextStyle(fontSize: 11, color: EcoColors.muted)),
        ]),
      );
}

class CollectionHistoryScreen extends StatelessWidget {
  const CollectionHistoryScreen({super.key});

  @override
  Widget build(BuildContext context) => AsyncView<List<CollectionRecord>>(
        load: context.read<Repository>().records,
        refreshEvery: const Duration(seconds: 30), // a finished collection appears here without leaving the tab
        builder: (context, items, _) => items.isEmpty
            ? ListView(children: const [EmptyState(icon: Icons.history, title: 'No collections yet')])
            : ListView.separated(
                padding: const EdgeInsets.all(16),
                itemCount: items.length,
                separatorBuilder: (_, _) => const SizedBox(height: 8),
                itemBuilder: (_, i) {
                  final r = items[i];
                  return Card(
                    child: ListTile(
                      leading: Icon(r.wasteType == 'PERISHABLE' ? Icons.eco : Icons.recycling, color: r.wasteType == 'PERISHABLE' ? EcoColors.green : EcoColors.info),
                      title: Text('${fmtKg(r.weightKg)} collected'),
                      subtitle: Text('${fmtDateTime(r.collectedAt)} · ${r.collectorName}\n${r.binCode} · ${r.requestCode}'),
                      isThreeLine: true,
                    ),
                  );
                },
              ),
      );
}

class ScheduleScreen extends StatelessWidget {
  const ScheduleScreen({super.key});

  @override
  Widget build(BuildContext context) => AsyncView<List<Schedule>>(
        load: context.read<Repository>().schedules,
        builder: (context, items, _) => items.isEmpty
            ? ListView(children: const [EmptyState(icon: Icons.calendar_month, title: 'No schedule yet', message: 'Collections also happen automatically when your bins are full.')])
            : ListView(padding: const EdgeInsets.all(16), children: [
                const Text('Regular collection days in your zone. Full bins are also collected automatically.', style: TextStyle(color: EcoColors.muted)),
                const SizedBox(height: 12),
                ...items.map((s) => Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Card(child: ListTile(leading: const Icon(Icons.event, color: EcoColors.green), title: Text(s.weekday), subtitle: Text('${s.window} · ${s.zoneName}'), trailing: WasteChip(s.wasteType))),
                    )),
              ]),
      );
}

class ServiceRequestsScreen extends StatelessWidget {
  const ServiceRequestsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final repo = context.read<Repository>();
    return AsyncView<List<Complaint>>(
      load: repo.complaints,
      builder: (context, items, reload) => ListView(padding: const EdgeInsets.all(16), children: [
        FilledButton.icon(
          icon: const Icon(Icons.add_comment_outlined),
          label: const Text('New service request'),
          onPressed: () async {
            final sent = await Navigator.push<bool>(context, MaterialPageRoute(builder: (_) => const NewComplaintScreen()));
            if (sent == true) reload();
          },
        ),
        const SizedBox(height: 12),
        if (items.isEmpty) const EmptyState(icon: Icons.support_agent, title: 'No requests', message: 'Report a missed collection, a damaged bin or a sensor problem.'),
        ...items.map((c) => Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Card(
                child: ListTile(
                  title: Text(c.subject, style: const TextStyle(fontWeight: FontWeight.w700)),
                  subtitle: Text('${humanize(c.kind)} · ${fmtDate(c.createdAt)}${c.resolution.isNotEmpty ? '\nReply: ${c.resolution}' : ''}'),
                  isThreeLine: c.resolution.isNotEmpty,
                  trailing: StatusChip(c.status, dense: true),
                ),
              ),
            )),
      ]),
    );
  }
}

class NewComplaintScreen extends StatefulWidget {
  const NewComplaintScreen({super.key});

  @override
  State<NewComplaintScreen> createState() => _NewComplaintScreenState();
}

class _NewComplaintScreenState extends State<NewComplaintScreen> {
  final _form = GlobalKey<FormState>();
  final _subject = TextEditingController();
  final _description = TextEditingController();
  String _kind = 'MISSED_COLLECTION';
  int? _binId;
  List<Bin> _bins = [];

  @override
  void initState() {
    super.initState();
    context.read<Repository>().bins().then((b) => mounted ? setState(() => _bins = b) : null).catchError((_) => null);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('New service request')),
        body: Form(
          key: _form,
          child: ListView(padding: const EdgeInsets.all(20), children: [
            DropdownButtonFormField<String>(
              initialValue: _kind,
              decoration: const InputDecoration(labelText: 'Type'),
              items: const {
                'MISSED_COLLECTION': 'Missed collection',
                'DAMAGED_BIN': 'Damaged bin',
                'SENSOR_PROBLEM': 'Sensor problem',
                'EXTRA_PICKUP': 'Extra pickup',
                'COLLECTOR_CONDUCT': 'Collector conduct',
                'OTHER': 'Other',
              }.entries.map((e) => DropdownMenuItem(value: e.key, child: Text(e.value))).toList(),
              onChanged: (v) => setState(() => _kind = v!),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<int?>(
              initialValue: _binId,
              decoration: const InputDecoration(labelText: 'Related bin (optional)'),
              items: [const DropdownMenuItem<int?>(value: null, child: Text('None')), ..._bins.map((b) => DropdownMenuItem<int?>(value: b.id, child: Text('${b.code} · ${b.wasteLabel}')))],
              onChanged: (v) => setState(() => _binId = v),
            ),
            const SizedBox(height: 12),
            TextFormField(controller: _subject, decoration: const InputDecoration(labelText: 'Subject'), validator: (v) => v == null || v.trim().isEmpty ? 'Required' : null),
            const SizedBox(height: 12),
            TextFormField(controller: _description, maxLines: 5, decoration: const InputDecoration(labelText: 'Description'),
                validator: (v) => v == null || v.trim().length < 5 ? 'Please describe the problem' : null),
            const SizedBox(height: 16),
            FilledButton(
              onPressed: () async {
                if (!_form.currentState!.validate()) return;
                final ok = await runAction(context, () async {
                  await context.read<Repository>().submitComplaint(kind: _kind, subject: _subject.text.trim(), description: _description.text.trim(), binId: _binId);
                  return true;
                }, success: 'Request submitted');
                if (ok && context.mounted) Navigator.pop(context, true);
              },
              child: const Text('Submit'),
            ),
          ]),
        ),
      );
}
