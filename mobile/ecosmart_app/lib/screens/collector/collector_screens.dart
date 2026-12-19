import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:provider/provider.dart';

import '../../core/formatters.dart';
import '../../core/theme.dart';
import '../../models/bin.dart';
import '../../models/collection.dart';
import '../../providers/auth_provider.dart';
import '../../services/repository.dart';
import '../../widgets/common.dart';


/// Open tasks, newest request first (a bin that just became full is at the top).
List<CollectionRequest> sortTasks(Iterable<CollectionRequest> tasks) => tasks.toList()
  ..sort((a, b) => (b.createdAt ?? DateTime(1970)).compareTo(a.createdAt ?? DateTime(1970)));

Color priorityColor(String p) => switch (p) {
      'URGENT' => EcoColors.danger,
      'HIGH' => EcoColors.warning,
      'LOW' => EcoColors.gray,
      _ => EcoColors.green,
    };

String dueIn(DateTime? deadline) {
  if (deadline == null) return '';
  final diff = deadline.difference(DateTime.now());
  if (diff.isNegative) return 'late by ${_span(-diff)}';
  return 'due in ${_span(diff)}';
}

String _span(Duration d) => d.inHours >= 24 ? '${d.inDays} d' : (d.inMinutes >= 60 ? '${d.inHours} h' : '${d.inMinutes} min');

enum _TaskFilter { all, fresh, active, transfer }

/// Waste collector home: today's numbers, next task, filterable task list, weekly performance.
class CollectorDashboard extends StatefulWidget {
  const CollectorDashboard({super.key, this.onOpenMap});
  final VoidCallback? onOpenMap;

  @override
  State<CollectorDashboard> createState() => _CollectorDashboardState();
}

class _CollectorDashboardState extends State<CollectorDashboard> {
  _TaskFilter _filter = _TaskFilter.all;

  bool _matches(CollectionRequest t) => switch (_filter) {
        _TaskFilter.all => true,
        _TaskFilter.fresh => t.status == 'ASSIGNED' || t.status == 'PENDING',
        _TaskFilter.active => t.status == 'ACCEPTED' || t.status == 'ON_THE_WAY',
        _TaskFilter.transfer => t.status == 'COLLECTED',
      };

  @override
  Widget build(BuildContext context) {
    final repo = context.read<Repository>();
    return AsyncView<Map<String, dynamic>>(
      load: repo.dashboard,
      refreshEvery: const Duration(seconds: 5), // new requests and live bin readings (ESP32 / Wokwi)
      builder: (context, d, reload) {
        final user = context.watch<AuthProvider>().user;
        final tasks = ((d['tasks'] as List?) ?? []).map((e) => CollectionRequest.fromJson(e as Map<String, dynamic>)).toList();
        final zones = ((d['zones'] as List?) ?? []).map((z) => z['name'] as String).toList();
        final stats = (d['stats'] as Map?)?.cast<String, dynamic>() ?? {};
        final open = sortTasks(tasks.where((t) => t.isOpen));
        final toTransfer = sortTasks(tasks.where((t) => t.status == 'COLLECTED'));
        final next = open.isEmpty ? null : open.first;
        final counts = {
          _TaskFilter.all: tasks.length,
          _TaskFilter.fresh: tasks.where((t) => t.status == 'ASSIGNED' || t.status == 'PENDING').length,
          _TaskFilter.active: tasks.where((t) => t.status == 'ACCEPTED' || t.status == 'ON_THE_WAY').length,
          _TaskFilter.transfer: toTransfer.length,
        };
        final visible = [...open, ...toTransfer].where(_matches).toList();
        final firstName = (user?.fullName ?? '').split(' ').first;

        Future<void> openTask(CollectionRequest t) async {
          await Navigator.push(context, MaterialPageRoute(builder: (_) => TaskDetailScreen(requestId: t.id)));
          reload();
        }

        return ListView(padding: const EdgeInsets.all(16), children: [
          HeroHeader(
            title: '${greeting()}${firstName.isEmpty ? '' : ', $firstName'}',
            subtitle: DateFormat('EEEE d MMMM').format(DateTime.now()),
            trailing: const EcoLogo(size: 44, light: true),
            chips: [
              HeaderChip(Icons.location_on_outlined, zones.isEmpty ? 'No zone assigned yet' : zones.join(', ')),
              if (user?.locationSharing == true) const HeaderChip(Icons.my_location, 'Sharing location'),
            ],
            bottom: Row(children: [
              HeaderStat('${open.length}', 'Open tasks'),
              const SizedBox(width: 8),
              HeaderStat('${d['completed_today'] ?? 0}', 'Done today'),
              const SizedBox(width: 8),
              HeaderStat(fmtKg(stats['kg_today'] ?? 0), 'Collected today'),
            ]),
          ),
          if (zones.isEmpty) ...[
            const SizedBox(height: 12),
            const CalloutCard(color: EcoColors.warning, icon: Icons.info_outline, title: 'Not assigned to a zone',
                message: 'Ask your administrator to assign you to a zone (Zone assignment). Tasks appear here automatically after that.'),
          ],
          if (toTransfer.isNotEmpty) ...[
            const SizedBox(height: 12),
            CalloutCard(
              color: EcoColors.info, icon: Icons.swap_horiz, title: '${toTransfer.length} collection(s) to transfer',
              message: 'Take the collected waste to a main bin and record the transfer.',
              action: 'Show', onAction: () => setState(() => _filter = _TaskFilter.transfer),
            ),
          ],
          if (next != null) ...[
            const SectionTitle('Next task'),
            _NextTaskCard(task: next, onOpen: () => openTask(next), onMap: widget.onOpenMap),
          ],
          SectionTitle('My tasks', trailing: widget.onOpenMap == null ? null : TextButton.icon(
            onPressed: widget.onOpenMap, icon: const Icon(Icons.map_outlined, size: 18), label: const Text('Map'))),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(children: [
              for (final (f, label) in const [
                (_TaskFilter.all, 'All'), (_TaskFilter.fresh, 'New'), (_TaskFilter.active, 'In progress'), (_TaskFilter.transfer, 'To transfer'),
              ])
                Padding(
                  padding: const EdgeInsets.only(right: 8),
                  child: ChoiceChip(
                    label: Text('$label (${counts[f]})'),
                    selected: _filter == f,
                    onSelected: (_) => setState(() => _filter = f),
                    selectedColor: EcoColors.softGreen,
                  ),
                ),
            ]),
          ),
          const SizedBox(height: 10),
          if (visible.isEmpty)
            Card(child: EmptyState(icon: Icons.task_alt, title: _filter == _TaskFilter.all ? 'No tasks right now' : 'Nothing here',
                message: 'New tasks appear here automatically when a bin in your zone is full.')),
          ...visible.map((t) => _TaskCard(task: t, onChanged: reload)),
          const SectionTitle('This week'),
          Row(children: [
            Expanded(child: KpiTile(label: 'Collections (7 days)', value: '${stats['collections_week'] ?? 0}', icon: Icons.inventory)),
            const SizedBox(width: 10),
            Expanded(child: KpiTile(label: 'Collected (7 days)', value: fmtKg(stats['kg_week'] ?? 0), icon: Icons.scale_outlined, color: EcoColors.info)),
          ]),
          const SizedBox(height: 8),
        ]);
      },
    );
  }
}

class _NextTaskCard extends StatelessWidget {
  const _NextTaskCard({required this.task, required this.onOpen, this.onMap});
  final CollectionRequest task;
  final VoidCallback onOpen;
  final VoidCallback? onMap;

  @override
  Widget build(BuildContext context) {
    final color = task.isDelayed ? EcoColors.danger : priorityColor(task.priority);
    return Card(
      clipBehavior: Clip.antiAlias,
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Container(
          color: color.withValues(alpha: 0.12),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
          child: Row(children: [
            Icon(Icons.flag, size: 18, color: color),
            const SizedBox(width: 6),
            Text('${humanize(task.priority)} priority', style: TextStyle(color: color, fontWeight: FontWeight.w800)),
            const Spacer(),
            Text(dueIn(task.deadline), style: TextStyle(color: color, fontWeight: FontWeight.w700, fontSize: 12)),
          ]),
        ),
        Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              CircleAvatar(
                backgroundColor: (task.isPerishable ? EcoColors.green : EcoColors.info).withValues(alpha: 0.12),
                child: Icon(task.isPerishable ? Icons.eco : Icons.recycling, color: task.isPerishable ? EcoColors.green : EcoColors.info),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(task.householdName, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17)),
                  Text(task.householdAddress?.isNotEmpty == true ? task.householdAddress! : task.zoneName, style: const TextStyle(color: EcoColors.muted)),
                ]),
              ),
              StatusChip(task.status, dense: true),
            ]),
            const SizedBox(height: 12),
            Row(children: [
              Expanded(child: FillBar(task.currentFill)),
              const SizedBox(width: 10),
              Text('${fmtPct(task.currentFill)} · ${fmtKg(task.currentWeightKg)}', style: const TextStyle(fontWeight: FontWeight.w700)),
            ]),
            if (task.householdContact?.isNotEmpty == true)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Row(children: [
                  const Icon(Icons.phone_outlined, size: 16, color: EcoColors.muted),
                  const SizedBox(width: 6),
                  Text(task.householdContact!, style: const TextStyle(color: EcoColors.muted)),
                ]),
              ),
            const SizedBox(height: 12),
            Row(children: [
              Expanded(child: FilledButton.icon(onPressed: onOpen, icon: const Icon(Icons.play_arrow), label: const Text('Open task'))),
              if (onMap != null) ...[
                const SizedBox(width: 10),
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(minimumSize: const Size(0, 50)),
                  onPressed: onMap, icon: const Icon(Icons.map_outlined), label: const Text('Map'),
                ),
              ],
            ]),
          ]),
        ),
      ]),
    );
  }
}

class _TaskCard extends StatelessWidget {
  const _TaskCard({required this.task, required this.onChanged});
  final CollectionRequest task;
  final VoidCallback onChanged;

  @override
  Widget build(BuildContext context) {
    final strip = task.isDelayed ? EcoColors.danger : (task.status == 'COLLECTED' ? EcoColors.info : priorityColor(task.priority));
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Card(
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: () async {
            await Navigator.push(context, MaterialPageRoute(builder: (_) => TaskDetailScreen(requestId: task.id)));
            onChanged();
          },
          child: Container(
            decoration: BoxDecoration(border: Border(left: BorderSide(color: strip, width: 5))),
            padding: const EdgeInsets.all(14),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Icon(task.isPerishable ? Icons.eco : Icons.recycling, color: task.isPerishable ? EcoColors.green : EcoColors.info),
                const SizedBox(width: 8),
                Expanded(child: Text(task.householdName, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16))),
                if (task.priority == 'HIGH' || task.priority == 'URGENT') Padding(padding: const EdgeInsets.only(right: 6), child: StatusChip(task.priority, dense: true)),
                StatusChip(task.status, dense: true),
              ]),
              const SizedBox(height: 4),
              Text('${task.code} · bin ${task.binCode}', style: const TextStyle(color: EcoColors.muted, fontSize: 12)),
              if (task.householdAddress?.isNotEmpty == true) Text(task.householdAddress!, style: const TextStyle(fontSize: 13)),
              const SizedBox(height: 8),
              Row(children: [Expanded(child: FillBar(task.currentFill)), const SizedBox(width: 8), Text('${fmtPct(task.currentFill)} · ${fmtKg(task.currentWeightKg)}')]),
              if (task.deadline != null && task.status != 'COLLECTED')
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Row(children: [
                    Icon(Icons.schedule, size: 14, color: task.isDelayed ? EcoColors.danger : EcoColors.muted),
                    const SizedBox(width: 4),
                    Text('${fmtDateTime(task.deadline)} · ${dueIn(task.deadline)}',
                        style: TextStyle(fontSize: 12, color: task.isDelayed ? EcoColors.danger : EcoColors.muted, fontWeight: task.isDelayed ? FontWeight.w700 : null)),
                  ]),
                ),
              if (task.status == 'COLLECTED')
                const Padding(
                  padding: EdgeInsets.only(top: 6),
                  child: Text('Collected · transfer it to a main bin', style: TextStyle(fontSize: 12, color: EcoColors.info, fontWeight: FontWeight.w700)),
                ),
            ]),
          ),
        ),
      ),
    );
  }
}

/// Map of the collector's open tasks (households) and the main bins of the zone.
class CollectorMapScreen extends StatelessWidget {
  const CollectorMapScreen({super.key});

  static const _kigali = LatLng(-1.9441, 30.0619);

  @override
  Widget build(BuildContext context) => AsyncView<Map<String, dynamic>>(
        load: context.read<Repository>().dashboard,
        refreshEvery: const Duration(seconds: 10),
        builder: (context, d, reload) {
          final tasks = ((d['tasks'] as List?) ?? []).map((e) => CollectionRequest.fromJson(e as Map<String, dynamic>))
              .where((t) => t.latitude != null && t.longitude != null).toList();
          final mainBins = ((d['main_bins'] as List?) ?? []).map((e) => Bin.fromJson(e as Map<String, dynamic>))
              .where((b) => b.latitude != null && b.longitude != null).toList();
          final points = [
            ...tasks.map((t) => LatLng(t.latitude!, t.longitude!)),
            ...mainBins.map((b) => LatLng(b.latitude!, b.longitude!)),
          ];
          final center = points.isEmpty
              ? _kigali
              : LatLng(points.map((p) => p.latitude).reduce((a, b) => a + b) / points.length,
                  points.map((p) => p.longitude).reduce((a, b) => a + b) / points.length);
          return Stack(children: [
            FlutterMap(
              options: MapOptions(initialCenter: center, initialZoom: points.isEmpty ? 12 : 15),
              children: [
                TileLayer(urlTemplate: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', userAgentPackageName: 'rw.ecosmart.ecosmart_app'),
                MarkerLayer(markers: [
                  for (final b in mainBins)
                    Marker(
                      point: LatLng(b.latitude!, b.longitude!),
                      width: 44,
                      height: 44,
                      child: GestureDetector(
                        onTap: () => showMessage(context, '${b.title}: ${fmtPct(b.fillPercent)} full (${b.wasteLabel})'),
                        child: Container(
                          decoration: BoxDecoration(color: EcoColors.darkGreen, borderRadius: BorderRadius.circular(10), border: Border.all(color: Colors.white, width: 2)),
                          child: const Icon(Icons.inventory_2, color: Colors.white, size: 22),
                        ),
                      ),
                    ),
                  for (final t in tasks)
                    Marker(
                      point: LatLng(t.latitude!, t.longitude!),
                      width: 46,
                      height: 46,
                      child: GestureDetector(
                        onTap: () => _showTask(context, t, reload),
                        child: Icon(Icons.location_on, size: 46,
                            color: t.status == 'COLLECTED' ? EcoColors.info : (t.isDelayed ? EcoColors.danger : priorityColor(t.priority))),
                      ),
                    ),
                ]),
              ],
            ),
            Positioned(
              left: 12,
              right: 12,
              top: 12,
              child: Card(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                  child: Wrap(spacing: 14, runSpacing: 6, crossAxisAlignment: WrapCrossAlignment.center, children: [
                    Text('${tasks.length} pickup(s) · ${mainBins.length} main bin(s)', style: const TextStyle(fontWeight: FontWeight.w800)),
                    _legend(EcoColors.green, 'Normal'),
                    _legend(EcoColors.warning, 'High'),
                    _legend(EcoColors.danger, 'Urgent / late'),
                    _legend(EcoColors.info, 'To transfer'),
                    _legend(EcoColors.darkGreen, 'Main bin'),
                  ]),
                ),
              ),
            ),
            if (points.isEmpty)
              const Center(child: Card(child: EmptyState(icon: Icons.map_outlined, title: 'Nothing to show yet', message: 'Your pickups appear on the map when tasks are assigned.'))),
            const Positioned(right: 8, bottom: 4, child: Text('© OpenStreetMap contributors', style: TextStyle(fontSize: 10))),
          ]);
        },
      );

  Widget _legend(Color c, String label) => Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(Icons.circle, size: 10, color: c),
        const SizedBox(width: 4),
        Text(label, style: const TextStyle(fontSize: 12)),
      ]);

  void _showTask(BuildContext context, CollectionRequest t, Future<void> Function() reload) => showModalBottomSheet(
        context: context,
        showDragHandle: true,
        builder: (c) => SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 16),
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Row(children: [
                Expanded(child: Text(t.householdName, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800))),
                StatusChip(t.status, dense: true),
              ]),
              Text('${t.code} · ${t.householdAddress ?? t.zoneName}', style: const TextStyle(color: EcoColors.muted)),
              const SizedBox(height: 10),
              Row(children: [WasteChip(t.wasteType), const SizedBox(width: 8), StatusChip(t.priority, dense: true), const Spacer(), Text(dueIn(t.deadline))]),
              const SizedBox(height: 10),
              FillBar(t.currentFill),
              const SizedBox(height: 14),
              FilledButton.icon(
                icon: const Icon(Icons.play_arrow),
                label: const Text('Open task'),
                onPressed: () async {
                  Navigator.pop(c);
                  await Navigator.push(context, MaterialPageRoute(builder: (_) => TaskDetailScreen(requestId: t.id)));
                  reload();
                },
              ),
            ]),
          ),
        ),
      );
}

class TaskDetailScreen extends StatefulWidget {
  const TaskDetailScreen({super.key, required this.requestId});
  final int requestId;

  @override
  State<TaskDetailScreen> createState() => _TaskDetailScreenState();
}

class _TaskDetailScreenState extends State<TaskDetailScreen> {
  Key _reloadKey = UniqueKey();

  void _refresh() => setState(() => _reloadKey = UniqueKey());

  @override
  Widget build(BuildContext context) {
    final repo = context.read<Repository>();
    return Scaffold(
      appBar: AppBar(title: const Text('Collection task')),
      body: AsyncView<CollectionRequest>(
        key: _reloadKey,
        load: () => repo.requestDetail(widget.requestId),
        refreshEvery: const Duration(seconds: 5), // live fill / weight of the bin
        builder: (context, t, reload) {
          final hasLocation = t.latitude != null && t.longitude != null;
          return ListView(padding: const EdgeInsets.all(16), children: [
            Card(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Row(children: [Text(t.code, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 18)), const Spacer(), StatusChip(t.status)]),
                  const SizedBox(height: 10),
                  _row(Icons.home_outlined, '${t.householdName} (${t.householdCode})'),
                  if (t.householdAddress?.isNotEmpty == true) _row(Icons.place_outlined, t.householdAddress!),
                  if (t.householdContact != null) _row(Icons.phone_outlined, t.householdContact!),
                  _row(Icons.qr_code_2, 'Bin ${t.binCode}'),
                  Padding(padding: const EdgeInsets.symmetric(vertical: 6), child: WasteChip(t.wasteType)),
                  const SizedBox(height: 6),
                  Row(children: [Expanded(child: FillBar(t.currentFill)), const SizedBox(width: 8), Text('${fmtPct(t.currentFill)} · ${fmtKg(t.currentWeightKg)}')]),
                  if (t.deadline != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text('Deadline ${fmtDateTime(t.deadline)}', style: const TextStyle(color: EcoColors.muted))),
                  if (t.notes.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 8), child: Text(t.notes)),
                ]),
              ),
            ),
            if (hasLocation) ...[
              const SizedBox(height: 12),
              ClipRRect(
                borderRadius: BorderRadius.circular(16),
                child: SizedBox(
                  height: 180,
                  child: FlutterMap(
                    options: MapOptions(initialCenter: LatLng(t.latitude!, t.longitude!), initialZoom: 16, interactionOptions: const InteractionOptions(flags: InteractiveFlag.pinchZoom | InteractiveFlag.drag)),
                    children: [
                      TileLayer(urlTemplate: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', userAgentPackageName: 'rw.ecosmart.ecosmart_app'),
                      MarkerLayer(markers: [Marker(point: LatLng(t.latitude!, t.longitude!), width: 40, height: 40, child: const Icon(Icons.location_on, color: EcoColors.danger, size: 40))]),
                    ],
                  ),
                ),
              ),
            ],
            const SizedBox(height: 16),
            ..._actions(context, t),
            if (t.record != null) ...[
              const SectionTitle('Collection record'),
              Card(child: ListTile(leading: const Icon(Icons.scale_outlined), title: Text(fmtKg(t.record!['weight_kg'])),
                  subtitle: Text('${humanize(t.record!['weight_source'] as String?)} · ${fmtDateTime(toDate(t.record!['collected_at']))}'),
                  trailing: t.record!['transfer_code'] != null ? Text(t.record!['transfer_code'] as String) : null)),
            ],
          ]);
        },
      ),
    );
  }

  Widget _row(IconData icon, String text) => Padding(
        padding: const EdgeInsets.only(bottom: 4),
        child: Row(children: [Icon(icon, size: 18, color: EcoColors.muted), const SizedBox(width: 8), Expanded(child: Text(text))]),
      );

  List<Widget> _actions(BuildContext context, CollectionRequest t) {
    final repo = context.read<Repository>();
    switch (t.status) {
      case 'ASSIGNED':
        return [
          FilledButton.icon(icon: const Icon(Icons.check), label: const Text('Accept task'), onPressed: () async {
            await runAction(context, () => repo.accept(t), success: 'Task accepted');
            _refresh();
          }),
          const SizedBox(height: 8),
          OutlinedButton.icon(icon: const Icon(Icons.close), label: const Text('Decline'), onPressed: () async {
            final reason = await askText(context, 'Decline task', label: 'Why can you not do this task?');
            if (reason == null || !context.mounted) return;
            if (await runAction(context, () => repo.decline(t, reason), success: 'Task returned to the supervisor') && context.mounted) Navigator.pop(context);
          }),
        ];
      case 'ACCEPTED':
        return [
          FilledButton.icon(icon: const Icon(Icons.directions_walk), label: const Text("I'm on the way"), onPressed: () async {
            await runAction(context, () => repo.start(t), success: 'Status: on the way');
            _refresh();
          }),
          const SizedBox(height: 8),
          OutlinedButton.icon(icon: const Icon(Icons.inventory), label: const Text('Confirm collection'), onPressed: () => _collect(context, t)),
        ];
      case 'ON_THE_WAY':
        return [
          FilledButton.icon(icon: const Icon(Icons.inventory), label: const Text('Confirm collection'), onPressed: () => _collect(context, t)),
          const SizedBox(height: 8),
          OutlinedButton.icon(icon: const Icon(Icons.report_problem_outlined), label: const Text('Could not collect'), onPressed: () async {
            final reason = await askText(context, 'Collection failed', label: 'What happened?');
            if (reason == null || !context.mounted) return;
            await runAction(context, () => repo.fail(t, reason), success: 'Reported. Supervisors are notified.');
            _refresh();
          }),
        ];
      case 'COLLECTED':
        return [
          FilledButton.icon(icon: const Icon(Icons.swap_horiz), label: const Text('Transfer to main bin'), onPressed: () async {
            await Navigator.push(context, MaterialPageRoute(builder: (_) => TransferScreen(task: t)));
            _refresh();
          }),
        ];
      default:
        return [Card(color: EcoColors.softGreen, child: ListTile(leading: const Icon(Icons.task_alt, color: EcoColors.green), title: Text('Status: ${humanize(t.status)}')))];
    }
  }

  Future<void> _collect(BuildContext context, CollectionRequest t) async {
    final result = await Navigator.push<Map<String, dynamic>>(context, MaterialPageRoute(builder: (_) => CollectionConfirmScreen(task: t)));
    if (result == null || !context.mounted) return;
    await runAction(context, () => context.read<Repository>().collect(t, weightKg: result['weight'] as double?, qrCode: result['qr'] as String?, notes: result['notes'] as String),
        success: 'Collection confirmed');
    _refresh();
  }
}

/// Weight + optional QR verification before confirming a collection.
class CollectionConfirmScreen extends StatefulWidget {
  const CollectionConfirmScreen({super.key, required this.task});
  final CollectionRequest task;

  @override
  State<CollectionConfirmScreen> createState() => _CollectionConfirmScreenState();
}

class _CollectionConfirmScreenState extends State<CollectionConfirmScreen> {
  final _form = GlobalKey<FormState>();
  final _weight = TextEditingController();
  final _notes = TextEditingController();
  String? _qr;
  bool _useSensor = true;

  @override
  Widget build(BuildContext context) {
    final t = widget.task;
    return Scaffold(
      appBar: AppBar(title: const Text('Confirm collection')),
      body: Form(
        key: _form,
        child: ListView(padding: const EdgeInsets.all(20), children: [
          Card(child: ListTile(leading: const Icon(Icons.home_outlined), title: Text(t.householdName), subtitle: Text('Bin ${t.binCode} · ${t.isPerishable ? 'Perishable' : 'Non-perishable'}'))),
          const SizedBox(height: 12),
          Card(
            child: ListTile(
              leading: Icon(_qr == null ? Icons.qr_code_scanner : Icons.verified, color: _qr == null ? EcoColors.muted : EcoColors.green),
              title: Text(_qr == null ? 'Scan bin QR code (recommended)' : 'Scanned: $_qr'),
              subtitle: _qr != null && _qr != t.binCode ? const Text('Does not match this task – the server will reject it.', style: TextStyle(color: EcoColors.danger)) : null,
              trailing: const Icon(Icons.chevron_right),
              onTap: () async {
                final code = await Navigator.push<String>(context, MaterialPageRoute(builder: (_) => const QrScanScreen(title: 'Scan household bin')));
                if (code != null) setState(() => _qr = code);
              },
            ),
          ),
          SwitchListTile(
            title: const Text('Use sensor weight'),
            subtitle: Text('Last measured: ${fmtKg(t.currentWeightKg)}'),
            value: _useSensor,
            onChanged: (v) => setState(() => _useSensor = v),
          ),
          if (!_useSensor)
            TextFormField(
              controller: _weight,
              keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: const InputDecoration(labelText: 'Weighed amount (kg)', suffixText: 'kg'),
              validator: (v) {
                final w = double.tryParse((v ?? '').replaceAll(',', '.'));
                if (w == null || w < 0) return 'Enter a valid weight';
                return null;
              },
            ),
          const SizedBox(height: 12),
          TextFormField(controller: _notes, decoration: const InputDecoration(labelText: 'Notes (optional)'), maxLines: 2),
          const SizedBox(height: 20),
          FilledButton(
            onPressed: () {
              if (!_form.currentState!.validate()) return;
              Navigator.pop(context, {
                'weight': _useSensor ? null : double.parse(_weight.text.replaceAll(',', '.')),
                'qr': _qr,
                'notes': _notes.text.trim(),
              });
            },
            child: const Text('Confirm collection'),
          ),
          const SizedBox(height: 8),
          const Text('Works offline: the confirmation is saved with the current time and sent automatically later.', style: TextStyle(color: EcoColors.muted, fontSize: 12), textAlign: TextAlign.center),
        ]),
      ),
    );
  }
}

class QrScanScreen extends StatefulWidget {
  const QrScanScreen({super.key, required this.title});
  final String title;

  @override
  State<QrScanScreen> createState() => _QrScanScreenState();
}

class _QrScanScreenState extends State<QrScanScreen> {
  bool _done = false;

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(widget.title)),
        body: Stack(children: [
          MobileScanner(onDetect: (capture) {
            final value = capture.barcodes.isNotEmpty ? capture.barcodes.first.rawValue : null;
            if (value != null && !_done) {
              _done = true;
              Navigator.pop(context, value.trim());
            }
          }),
          Center(child: Container(width: 240, height: 240, decoration: BoxDecoration(border: Border.all(color: Colors.white, width: 3), borderRadius: BorderRadius.circular(20)))),
          Positioned(
            bottom: 24,
            left: 24,
            right: 24,
            child: FilledButton.tonal(
              onPressed: () async {
                final code = await askText(context, 'Enter bin code', label: 'e.g. BIN-000001');
                if (code != null && context.mounted) Navigator.pop(context, code.toUpperCase());
              },
              child: const Text('Enter code manually'),
            ),
          ),
        ]),
      );
}

class TransferScreen extends StatefulWidget {
  const TransferScreen({super.key, required this.task});
  final CollectionRequest task;

  @override
  State<TransferScreen> createState() => _TransferScreenState();
}

class _TransferScreenState extends State<TransferScreen> {
  final _weight = TextEditingController();
  final _notes = TextEditingController();
  int? _mainBinId;
  String? _qr;

  @override
  Widget build(BuildContext context) {
    final t = widget.task;
    final repo = context.read<Repository>();
    final collected = toDouble(t.record?['weight_kg']);
    return Scaffold(
      appBar: AppBar(title: const Text('Transfer to main bin')),
      body: AsyncView<List<Bin>>(
        load: () => repo.mainBins(zone: t.zoneId, wasteType: t.wasteType),
        builder: (context, bins, _) => ListView(padding: const EdgeInsets.all(20), children: [
          Card(child: ListTile(leading: const Icon(Icons.inventory), title: Text('${fmtKg(collected)} collected from ${t.householdName}'), subtitle: Text('${t.code} · ${t.isPerishable ? 'Perishable' : 'Non-perishable'}'))),
          const SectionTitle('Destination main bin'),
          if (bins.isEmpty) const Card(child: EmptyState(icon: Icons.inventory_2_outlined, title: 'No main bin for this category in your zone')),
          RadioGroup<int>(
            groupValue: _mainBinId,
            onChanged: (v) => setState(() => _mainBinId = v),
            child: Column(children: bins.map((b) {
              final projected = b.weightKg + collected;
              final full = projected > b.maxWeightKg * 1.1;
              return Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Card(
                  child: RadioListTile<int>(
                    value: b.id,
                    enabled: !full,
                    title: Text(b.collectionPointName ?? b.code),
                    subtitle: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text('${b.code} · ${fmtKg(b.weightKg)} / ${fmtKg(b.maxWeightKg)}'),
                      const SizedBox(height: 4),
                      FillBar(b.fillPercent),
                      if (full) const Text('Full – choose another bin', style: TextStyle(color: EcoColors.danger)),
                    ]),
                  ),
                ),
              );
            }).toList()),
          ),
          Card(
            child: ListTile(
              leading: Icon(_qr == null ? Icons.qr_code_scanner : Icons.verified, color: _qr == null ? EcoColors.muted : EcoColors.green),
              title: Text(_qr == null ? 'Scan main bin QR code (optional)' : 'Scanned: $_qr'),
              onTap: () async {
                final code = await Navigator.push<String>(context, MaterialPageRoute(builder: (_) => const QrScanScreen(title: 'Scan main bin')));
                if (code == null) return;
                final match = bins.where((b) => b.code == code).toList();
                setState(() {
                  _qr = code;
                  if (match.isNotEmpty) _mainBinId = match.first.id;
                });
              },
            ),
          ),
          const SizedBox(height: 12),
          TextField(controller: _weight, keyboardType: const TextInputType.numberWithOptions(decimal: true),
              decoration: InputDecoration(labelText: 'Transferred weight (kg)', hintText: 'Default: ${fmtKg(collected)}', suffixText: 'kg')),
          const SizedBox(height: 12),
          TextField(controller: _notes, decoration: const InputDecoration(labelText: 'Notes (optional)')),
          const SizedBox(height: 20),
          FilledButton(
            onPressed: _mainBinId == null
                ? null
                : () async {
                    final w = _weight.text.trim().isEmpty ? null : double.tryParse(_weight.text.replaceAll(',', '.'));
                    if (_weight.text.trim().isNotEmpty && (w == null || w <= 0)) {
                      showMessage(context, 'Enter a valid weight', error: true);
                      return;
                    }
                    final ok = await runAction(context, () => repo.transfer(t, _mainBinId!, weightKg: w, qrCode: _qr, notes: _notes.text.trim()), success: 'Transfer recorded');
                    if (ok && context.mounted) Navigator.pop(context);
                  },
            child: const Text('Confirm transfer'),
          ),
        ]),
      ),
    );
  }
}

class CollectorMainBinsScreen extends StatelessWidget {
  const CollectorMainBinsScreen({super.key});

  @override
  Widget build(BuildContext context) => AsyncView<List<Bin>>(
        load: () => context.read<Repository>().mainBins(),
        refreshEvery: const Duration(seconds: 60),
        builder: (context, bins, _) => bins.isEmpty
            ? ListView(children: const [EmptyState(icon: Icons.inventory_2_outlined, title: 'No main bins in your zone')])
            : ListView(padding: const EdgeInsets.all(16), children: bins.map((b) => Padding(padding: const EdgeInsets.only(bottom: 10), child: BinCard(bin: b))).toList()),
      );
}

class CollectorHistoryScreen extends StatelessWidget {
  const CollectorHistoryScreen({super.key});

  @override
  Widget build(BuildContext context) => AsyncView<List<CollectionRecord>>(
        load: context.read<Repository>().records,
        builder: (context, items, _) {
          final total = items.fold<double>(0, (s, r) => s + r.weightKg);
          return ListView(padding: const EdgeInsets.all(16), children: [
            Row(children: [
              Expanded(child: KpiTile(label: 'Collections', value: '${items.length}', icon: Icons.inventory)),
              const SizedBox(width: 10),
              Expanded(child: KpiTile(label: 'Collected', value: fmtKg(total), icon: Icons.scale_outlined, color: EcoColors.info)),
            ]),
            const SizedBox(height: 12),
            if (items.isEmpty) const EmptyState(icon: Icons.history, title: 'No collections yet'),
            ...items.map((r) => Card(
                  child: ListTile(
                    leading: Icon(r.wasteType == 'PERISHABLE' ? Icons.eco : Icons.recycling, color: r.wasteType == 'PERISHABLE' ? EcoColors.green : EcoColors.info),
                    title: Text('${r.householdName} · ${fmtKg(r.weightKg)}'),
                    subtitle: Text('${fmtDateTime(r.collectedAt)} · ${r.requestCode}'),
                    trailing: r.transferCode != null ? const Icon(Icons.swap_horiz, color: EcoColors.green) : const Icon(Icons.pending_outlined, color: EcoColors.warning),
                  ),
                )),
          ]);
        },
      );
}
