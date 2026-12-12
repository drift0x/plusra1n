import SwiftUI

struct ResearchView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Screen(title: "Research", subtitle: "Porting progress for \(model.target.version).") {
            HStack(spacing: 12) {
                let needed = model.kernel.total - model.kernel.held
                stat("Kernel stages",
                     model.kernel.held > 0 ? "\(model.kernel.ported) of \(needed) needed" : "\(model.kernel.ported)/\(model.kernel.total)",
                     needed > 0 && model.kernel.ported >= needed ? Theme.good : Theme.warn,
                     note: model.kernel.held > 0 ? "+\(model.kernel.held) optional, held" : nil)
                stat("Drivers to transplant", model.survey.isEmpty ? "—" : "\(model.survey.count)", Theme.accent)
                stat("Donor", model.target.donor, .secondary)
            }

            if model.target.version.hasPrefix("iOS 17") || model.target.id.hasPrefix("t17-") {
                PhoneToolsCard()
            }
            AppleAppsCard()
            if model.target.version.hasPrefix("iOS 16") {
                MaintenanceCard()
            }

            Card(padding: 0) {
                VStack(spacing: 0) {
                    HStack {
                        Text("Phone-only drivers").font(.headline)
                        Spacer()
                        Button("Run survey", action: model.runSurvey).disabled(model.busy)
                    }
                    .padding(16)
                    ProgressStrip(action: "survey").padding(.horizontal, 16).padding(.bottom, 12)
                    Divider()
                    if model.survey.isEmpty {
                        Text("Run the survey to list the 6s Plus drivers the iPad 5 kernel doesn't have. Each one becomes a transplant stage.")
                            .font(.callout).foregroundStyle(.secondary)
                            .padding(16)
                    }
                    ForEach(model.survey) { row in
                        HStack {
                            Text(row.stage).font(.callout.monospaced()).frame(width: 44, alignment: .leading)
                            Text(row.driver).fontWeight(.medium)
                            Image(systemName: "arrow.right").font(.caption).foregroundStyle(.tertiary)
                            Text(row.slot).foregroundStyle(.secondary)
                            Spacer()
                            Pill(text: row.verdict.rawValue, color: color(row.verdict))
                        }
                        .padding(.horizontal, 16).padding(.vertical, 9)
                        Divider().padding(.leading, 16)
                    }
                }
            }

            Card {
                Label("The survey reads the iPad kernel and checks that each iPhone driver can still be moved into it. Run it again after changing the target build.",
                      systemImage: "magnifyingglass")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    func stat(_ title: String, _ value: String, _ color: Color, note: String? = nil) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.caption).foregroundStyle(.secondary)
                Text(value).font(.title3.weight(.semibold)).foregroundStyle(color).lineLimit(1)
                if let note { Text(note).font(.caption2).foregroundStyle(.secondary) }
            }
        }
    }

    func color(_ verdict: SurveyRow.Verdict) -> Color {
        switch verdict {
        case .portable, .native: return Theme.good
        case .newSlot: return Theme.warn
        case .blocked: return Theme.bad
        case .unknown: return .secondary
        }
    }
}


/// Fixes on the installed iOS 16 system that can be re-applied or undone. Each needs the matching SSH ramdisk booted.
struct MaintenanceCard: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                Text("Installed system fixes").font(.headline)
                Text("Boot the \(model.target.version) SSH ramdisk first (Boot screen), except where a row says otherwise. Each fix keeps the original file on the phone.")
                    .font(.callout).foregroundStyle(.secondary)
                row("Display fix (backboardd)",
                    "Lets the 6s Plus proximity sensor through, so the screen comes up.",
                    primary: ("Re-apply", "install backboardd-proximity-patch"),
                    secondary: ("Restore original", "install backboardd-proximity-restore"))
                row("Haptics fix (VirtualAudio)",
                    "Partial fix: the audio plug-in accepts the Taptic Engine again. Vibration itself is still being worked on.",
                    primary: ("Re-apply", "install virtualaudio-haptics-patch"),
                    secondary: ("Restore original", "install virtualaudio-haptics-restore"))
                row("Haptics engine (experiment)",
                    "Adds the iPhone 8's Taptic Engine data so the phone can vibrate, at half strength. If vibration sounds harsh or rattles, remove it. Needs the haptics fix above.",
                    primary: ("Add", "install haptics-engine"),
                    secondary: ("Remove", "install haptics-engine-remove"))
                row("System placeholder volume",
                    "Empty System-role volume so iOS finds its boot container. Created once; nothing to undo day to day.",
                    primary: ("Check / create", "install system-role-placeholder"), secondary: nil)
            }
        }
    }

    private func row(_ title: String, _ detail: String, primary: (String, String), secondary: (String, String)?) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).fontWeight(.medium)
                    Text(detail).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if let secondary {
                    Button(secondary.0) { model.runMaintenance(secondary.1, title: "\(title): \(secondary.0.lowercased())") }
                        .disabled(model.busy)
                }
                Button(primary.0) { model.runMaintenance(primary.1, title: "\(title): \(primary.0.lowercased())") }
                    .disabled(model.busy)
            }
            ProgressStrip(actions: [primary.1] + (secondary.map { [$0.1] } ?? []))
        }
    }
}

