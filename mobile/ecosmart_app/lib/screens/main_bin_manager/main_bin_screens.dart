import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../../core/formatters.dart';
import '../../core/theme.dart';
import '../../models/bin.dart';
import '../../models/collection.dart';
import '../../models/user.dart';
import '../../providers/auth_provider.dart';
import '../../services/repository.dart';
import '../../widgets/common.dart';
import '../../widgets/esp_board.dart';
import '../household/household_screens.dart';

/// Main collection bins (main bin managers see their own; supervisors see their zones).
class MainBinsScreen extends StatelessWidget {
  const MainBinsScreen({super.key});

  @override
  Widget build(BuildContext context) => AsyncView<List<Bin>>(
        load: () => context.read<Repository>().mainBins(),
        refreshEvery: const Duration(seconds: 30),
        builder: (context, bins, reload) => bins.isEmpty
            ? ListView(children: const [EmptyState(icon: Icons.inventory_2_outlined, title: 'No main bins assigned')])
            : ListView(
                padding: const EdgeInsets.all(16),
                children: bins
                    .map((b) => Padding(
                          padding: const EdgeInsets.only(bottom: 10),
                          child: BinCard(bin: b, onTap: () async {
                            await Navigator.push(context, MaterialPageRoute(builder: (_) => MainBinDetailScreen(bin: b)));
                            reload();
                          }),
                        ))
                    .toList(),
              ),
      );
}

class MainBinDetailScreen extends StatelessWidget {
  const MainBinDetailScreen({super.key, required this.bin});
  final Bin bin;

  @override
  Widget build(BuildContext context) {
    final repo = context.read<Repository>();
    final role = context.read<AuthProvider>().user!.role;
    final canRequestTruck = const {UserRole.mainBinManager, UserRole.superAdmin, UserRole.admin, UserRole.platformStaff}.contains(role);
    return Scaffold(
      appBar: AppBar(title: Text(bin.code)),
      body: AsyncView<(Bin, List<WasteTransfer>, List<MainBinRequest>)>(
        load: () async {
          final r = await Future.wait([repo.bin(bin.id), repo.transfers(query: {'destination_main_bin': bin.id}), repo.truckRequests(query: {'main_bin': bin.id})]);
          return (r[0] as Bin, r[1] as List<WasteTransfer>, r[2] as List<MainBinRequest>);
        },
        refreshEvery: const Duration(seconds: 5), // the LEDs follow the sensor readings (ESP32 every 5 s)
        builder: (context, data, reload) {
          final (b, transfers, trucks) = data;
          final open = trucks.where((t) => const {'PENDING', 'TRUCK_REQUESTED', 'ASSIGNED', 'ACCEPTED', 'ON_ROUTE', 'PICKED_UP'}.contains(t.status)).toList();
          return ListView(padding: const EdgeInsets.all(16), children: [
            Card(
              child: Padding(
                padding: const EdgeInsets.all(18),
                child: Column(children: [
                  Row(children: [WasteChip(b.wasteType), const Spacer(), StatusChip(b.status)]),
                  Text(b.collectionPointName ?? '', style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 17)),
                  const SizedBox(height: 10),
                  Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
                    FillGauge(percent: b.fillPercent, size: 120, label: 'fill level'),
                    FillGauge(percent: b.weightUtilization.clamp(0, 100).toDouble(), size: 120, label: 'weight used'),
                  ]),
                  if (b.deviceId != null) ...[const SizedBox(height: 12), EspLeds(bin: b)],
                  AssigneeLine(bin: b),
                  const SizedBox(height: 10),
                  Text('${fmtKg(b.weightKg)} measured · ${fmtKg(b.ledgerWeightKg)} received since last pickup · capacity ${fmtKg(b.maxWeightKg)}',
                      textAlign: TextAlign.center, style: const TextStyle(color: EcoColors.muted, fontSize: 12)),
                ]),
              ),
            ),
            const SizedBox(height: 12),
            if (canRequestTruck && open.isEmpty)
              FilledButton.icon(
                icon: const Icon(Icons.local_shipping_outlined),
                label: const Text('Request a truck'),
                onPressed: () async {
                  final notes = await askText(context, 'Request a truck', label: 'Notes (optional)', required: false);
                  if (notes == null || !context.mounted) return;
                  await runAction(context, () => repo.requestTruckForBin(b.id, notes: notes), success: 'Truck requested');
                  reload();
                },
              ),
            ...open.map((t) => _TruckCard(t: t, onChanged: reload, canRequest: canRequestTruck)),
            const SectionTitle('Incoming transfers'),
            if (transfers.isEmpty) const Card(child: ListTile(title: Text('No transfers yet'))),
            ...transfers.take(20).map((t) => Card(
                  child: ListTile(
                    leading: const Icon(Icons.swap_horiz, color: EcoColors.green),
                    title: Text('${fmtKg(t.weightKg)} from ${t.sourceBinCode}'),
                    subtitle: Text('${t.collectorName} · ${fmtDateTime(t.transferredAt)}'),
                  ),
                )),
            const SectionTitle('Pickup history'),
            ...trucks.where((t) => t.status == 'COMPLETED').take(10).map((t) => Card(
                  child: ListTile(
                    leading: const Icon(Icons.local_shipping, color: EcoColors.darkGreen),
                    title: Text('${t.code} · ${fmtKg(t.pickupWeightKg)}'),
                    subtitle: Text('${t.vehicleRegistration ?? ''} → ${t.destinationName ?? ''}\n${fmtDateTime(t.completedAt)}'),
                    isThreeLine: true,
                  ),
                )),
            const SizedBox(height: 8),
            TextButton.icon(
              onPressed: () => Navigator.push(context, MaterialPageRoute(builder: (_) => BinDetailScreen(binId: b.id))),
              icon: const Icon(Icons.show_chart),
              label: const Text('Sensor history'),
            ),
          ]);
        },
      ),
    );
  }
}

class _TruckCard extends StatelessWidget {
  const _TruckCard({required this.t, required this.onChanged, required this.canRequest});
  final MainBinRequest t;
  final VoidCallback onChanged;
  final bool canRequest;

  @override
  Widget build(BuildContext context) => Card(
        color: const Color(0xFFFFFBEB),
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [const Icon(Icons.local_shipping_outlined), const SizedBox(width: 8), Text(t.code, style: const TextStyle(fontWeight: FontWeight.w800)), const Spacer(), StatusChip(t.status, dense: true)]),
            const SizedBox(height: 6),
            Text(t.vehicleRegistration != null ? 'Truck ${t.vehicleRegistration} · ${t.driverName}' : 'No truck assigned yet', style: const TextStyle(color: EcoColors.muted)),
            if (t.status == 'PENDING' && canRequest) ...[
              const SizedBox(height: 10),
              FilledButton(
                onPressed: () async {
                  await runAction(context, () => context.read<Repository>().requestTruck(t), success: 'Truck requested');
                  onChanged();
                },
                child: const Text('Request truck'),
              ),
            ],
          ]),
        ),
      );
}

class TruckRequestsScreen extends StatelessWidget {
  const TruckRequestsScreen({super.key});

  @override
  Widget build(BuildContext context) => AsyncView<List<MainBinRequest>>(
        load: () => context.read<Repository>().truckRequests(),
        refreshEvery: const Duration(seconds: 30),
        builder: (context, items, reload) => items.isEmpty
            ? ListView(children: const [EmptyState(icon: Icons.local_shipping_outlined, title: 'No truck requests yet')])
            : ListView(
                padding: const EdgeInsets.all(16),
                children: items
                    .map((t) => Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: Card(
                            child: ListTile(
                              leading: Icon(t.wasteType == 'PERISHABLE' ? Icons.eco : Icons.recycling, color: t.wasteType == 'PERISHABLE' ? EcoColors.green : EcoColors.info),
                              title: Text('${t.code} · ${t.mainBinCode}'),
                              subtitle: Text('${t.collectionPointName}\n${t.vehicleRegistration ?? 'No truck'} · ${fmtDateTime(t.createdAt)}'),
                              isThreeLine: true,
                              trailing: StatusChip(t.status, dense: true),
                            ),
                          ),
                        ))
                    .toList(),
              ),
      );
}

class IncomingTransfersScreen extends StatelessWidget {
  const IncomingTransfersScreen({super.key});

  @override
  Widget build(BuildContext context) => AsyncView<List<WasteTransfer>>(
        load: () => context.read<Repository>().transfers(),
        builder: (context, items, _) => items.isEmpty
            ? ListView(children: const [EmptyState(icon: Icons.swap_horiz, title: 'No incoming transfers')])
            : ListView(
                padding: const EdgeInsets.all(16),
                children: items
                    .map((t) => Card(
                          child: ListTile(
                            leading: const Icon(Icons.move_to_inbox, color: EcoColors.green),
                            title: Text('${fmtKg(t.weightKg)} → ${t.destinationCode}'),
                            subtitle: Text('${t.sourceBinCode} · ${t.collectorName} · ${fmtDateTime(t.transferredAt)}'),
                          ),
                        ))
                    .toList(),
              ),
      );
}
