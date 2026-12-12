import SwiftUI

struct BootView: View {
    @EnvironmentObject var model: AppModel
    var openDFUGuide: () -> Void
    var openConsole: () -> Void = {}

    var body: some View {
        Screen(title: "Boot", subtitle: "Tethered boot after every restart or dead battery.") {
            if !model.problems.isEmpty { ProblemsCard() }
            DeviceCard()
            TargetPicker()

            if model.bootStage != nil {
                BootProgressCard().transition(.opacity.combined(with: .move(edge: .top)))
            } else if model.bootArmed {
                WaitingForDFUCard(openDFUGuide: openDFUGuide).transition(.opacity.combined(with: .move(edge: .top)))
            } else {
                Card {
                    VStack(alignment: .leading, spacing: 14) {
                        Button(action: model.boot) {
                            Text("Boot \(model.target.name)")
                                .font(.title3.weight(.semibold))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 10)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(Theme.accent)
                        .controlSize(.large)
                        .disabled(model.busy || model.target.status == .planned)   // no phone visible: pressing arms it for DFU

                        if model.activeAction == "prepare" {
                            Label("Building this test's iOS 17 kernel and boot files on the Mac (about 3–5 minutes; macOS may ask for your password). The phone isn't needed yet: it boots by itself once it's in DFU.",
                                  systemImage: "hammer")
                                .font(.callout).foregroundStyle(Theme.accent)
                            ProgressStrip(action: "prepare")
                        }

                        if isFullSystemBoot {
                            Toggle(isOn: $model.verboseBoot) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Verbose boot")
                                    Text(model.verboseBoot
                                         ? "Shows scrolling boot text on the phone."
                                         : "Boots to the Apple logo.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            .toggleStyle(.switch)
                            .disabled(model.busy)
                        }

                        if model.device == .none {
                            Label("Plug in the iPhone to start.", systemImage: "cable.connector")
                                .font(.callout).foregroundStyle(.secondary)
                        } else if !model.device.isReady {
                            Label("Press Boot. The steps for DFU mode appear here, and it boots by itself once the Mac sees DFU.",
                                  systemImage: "hand.tap")
                                .font(.callout).foregroundStyle(.secondary)
                        } else if model.target.status == .research {
                            Label("Research boot: \(model.target.note)", systemImage: "flask")
                                .font(.callout).foregroundStyle(Theme.warn)
                        } else if model.target.status == .testing {
                            Label("Works, still being tested: \(model.target.note)", systemImage: "checkmark.seal")
                                .font(.callout).foregroundStyle(Theme.accent)
                        }
                    }
                }
            }

            LiveConsoleCard(openConsole: openConsole)
            RecentLog(limit: 6)
        }
        .animation(.easeInOut(duration: 0.25), value: model.bootArmed)
        .animation(.easeInOut(duration: 0.25), value: model.bootStage)
    }

    /// The Boot button's engine command is a full-system iOS boot (not a ramdisk).
    private var isFullSystemBoot: Bool {
        model.target.bootCommand.contains("ios16") && !model.target.bootCommand.contains("ios16-sshrd")
    }
}

/// Shown after pressing Boot while the phone is not in DFU yet: the steps inline, and it boots by itself.
struct WaitingForDFUCard: View {
    @EnvironmentObject var model: AppModel
    var openDFUGuide: () -> Void
    /// Fixed when the card appears (the phone leaves USB while the buttons are held).
    @State private var timing = DFUTiming.fromNormal

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 10) {
                    ProgressView().controlSize(.small)
                    Text("Waiting for DFU mode").font(.headline)
                    Spacer()
                    Button("Cancel", action: model.cancelArmedBoot)
                }
                VStack(alignment: .leading, spacing: 8) {
                    step(1, "Hold **Side + Home** together for \(timing.holdBoth) seconds.")
                    step(2, "Let go of **Side**, keep holding **Home** for \(timing.holdHome) more seconds.")
                    step(3, "Let go. The screen stays black: that's DFU.")
                }
                HStack {
                    Text("\(model.target.name) boots by itself as soon as the Mac sees DFU.")
                        .font(.callout).foregroundStyle(.secondary)
                    Spacer()
                    Button("Guided timer", action: openDFUGuide).buttonStyle(.link)
                }
            }
        }
        .onAppear { timing = model.dfuTiming }
    }

    func step(_ n: Int, _ text: LocalizedStringKey) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text("\(n)").font(.callout.weight(.semibold)).foregroundStyle(Theme.accent)
                .frame(width: 22, height: 22).background(Circle().fill(Theme.accent.opacity(0.15)))
            Text(text)
        }
    }
}

/// Live boot progress, ticked off from the engine's output.
struct BootProgressCard: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                Text("Booting \(model.target.name)").font(.headline)
                ProgressStrip(action: "boot")
                ForEach(Array(BootStage.all.enumerated()), id: \.element.id) { index, stage in
                    let current = model.bootStage ?? -1
                    let finished = index < current || (!model.busy && index == current)
                    HStack(spacing: 10) {
                        ZStack {
                            if finished {
                                Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.good)
                                    .transition(.scale.combined(with: .opacity))
                            } else if index == current {
                                ProgressView().controlSize(.small)
                            } else {
                                Circle().strokeBorder(.quaternary).frame(width: 16, height: 16)
                            }
                        }
                        .frame(width: 20, height: 20)
                        Text(stage.title).foregroundStyle(index <= current ? .primary : .secondary)
                    }
                }
            }
        }
    }
}

/// Startup check: only shown when something is missing.
struct ProblemsCard: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 6) {
                Label("Something needs attention before booting", systemImage: "exclamationmark.triangle.fill")
                    .font(.headline).foregroundStyle(Theme.warn)
                ForEach(model.problems, id: \.self) { Text("• \($0)").font(.callout).foregroundStyle(.secondary) }
                if model.problems.contains(AppModel.rosettaProblem) {
                    Button(model.installingRosetta ? "Installing Rosetta…" : "Install Rosetta") { model.installRosetta() }
                        .buttonStyle(.borderedProminent).tint(Theme.accent)
                        .disabled(model.installingRosetta)
                }
            }
        }
    }
}

struct DeviceCard: View {
    @EnvironmentObject var model: AppModel

    var tint: Color {
        switch model.device {
        case .dfu: return Theme.good
        case .booting: return Theme.accent
        case .none: return .secondary
        default: return Theme.warn
        }
    }

    /// What to do next, in plain words.
    var guidance: String {
        switch model.device {
        case .recovery: return "In Recovery mode. Press Boot and follow the DFU steps."
        case .normal(_, let version): return "Running \(version). Press Boot and follow the DFU steps."
        case .dfu: return "In DFU mode. Ready to boot."
        default: return model.device.detail
        }
    }

    var body: some View {
        Card {
            HStack(spacing: 16) {
                Image(systemName: model.device.symbol)
                    .font(.system(size: 30, weight: .medium))
                    .foregroundStyle(tint)
                    .frame(width: 54, height: 54)
                    .background(tint.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                    .symbolEffect(.pulse, isActive: model.device == .none)
                VStack(alignment: .leading, spacing: 3) {
                    Text(model.device.title).font(.title3.weight(.semibold))
                    Text(guidance).foregroundStyle(.secondary)
                }
                Spacer()
            }
        }
    }
}

struct TargetPicker: View {
    @EnvironmentObject var model: AppModel
    @State private var showExperiments = false
    @State private var showLadder = false

    private var main: [PortTarget] { PortTarget.all.filter { !$0.isExperiment } }
    private var tests: [PortTarget] { PortTarget.all.filter { $0.isExperiment && !$0.isKernelStep } }
    private var ladder: [PortTarget] { PortTarget.all.filter(\.isKernelStep) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            section("iOS 17.7.11", main.filter { $0.version.hasPrefix("iOS 17") })
            section("iOS 16", main.filter { !$0.version.hasPrefix("iOS 17") })
            DisclosureGroup(isExpanded: $showExperiments) {
                VStack(alignment: .leading, spacing: 10) {
                    TargetGrid(targets: tests)
                    DisclosureGroup(isExpanded: $showLadder) {
                        TargetGrid(targets: ladder).padding(.top, 8)
                    } label: {
                        Text("Earlier kernel steps (the iOS 17 bring-up ladder)")
                            .font(.caption.weight(.medium)).foregroundStyle(.secondary)
                            .contentShape(Rectangle())
                            .onTapGesture { withAnimation { showLadder.toggle() } }
                    }
                }
                .padding(.top, 8)
            } label: {
                Label("Experiments (RAM only)", systemImage: "flask")
                    .font(.callout.weight(.medium)).foregroundStyle(.secondary)
                    .contentShape(Rectangle())
                    .onTapGesture { withAnimation { showExperiments.toggle() } }
            }
        }
        .onAppear { reveal(model.target) }
        .onChange(of: model.target) { _, target in reveal(target) }
    }

    @ViewBuilder
    private func section(_ title: String, _ targets: [PortTarget]) -> some View {
        if !targets.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary).textCase(.uppercase)
                TargetGrid(targets: targets)
            }
        }
    }

    private func reveal(_ target: PortTarget) {
        if target.isExperiment { showExperiments = true }
        if target.isKernelStep { showLadder = true }
    }
}

struct TargetGrid: View {
    @EnvironmentObject var model: AppModel
    let targets: [PortTarget]
    private let columns = [GridItem(.adaptive(minimum: 205), spacing: 12)]

    var body: some View {
        LazyVGrid(columns: columns, alignment: .leading, spacing: 12) {
            ForEach(targets) { target in
                let selected = model.target == target
                Button { model.select(target) } label: {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .center, spacing: 6) {
                            Text(target.version).font(.headline).lineLimit(1)
                            Spacer(minLength: 6)
                            Pill(text: target.status.rawValue, color: Theme.color(target.status))
                        }
                        Text(target.kind).font(.subheadline).foregroundStyle(.primary.opacity(0.85)).lineLimit(1)
                        Text(target.donor).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                    .padding(14)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    .background(selected ? Theme.accent.opacity(0.08) : Color.clear, in: RoundedRectangle(cornerRadius: 12))
                    .background(.background.secondary, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12)
                        .strokeBorder(selected ? Theme.accent : Color.secondary.opacity(0.2), lineWidth: selected ? 2 : 1))
                    .contentShape(RoundedRectangle(cornerRadius: 12))
                    .animation(.easeInOut(duration: 0.18), value: selected)
                }
                .buttonStyle(.plain)
                .help(target.note)
                .disabled(target.status == .planned || model.busy)
                .opacity(target.status == .planned ? 0.5 : 1)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }
}

struct RecentLog: View {
    @EnvironmentObject var model: AppModel
    var limit: Int

    var body: some View {
        if !model.log.isEmpty {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(model.log.suffix(limit)) { line in
                        Text(line.text)
                            .font(.callout.monospaced())
                            .foregroundStyle(Theme.color(line.tone))
                    }
                }
            }
        }
    }
}
