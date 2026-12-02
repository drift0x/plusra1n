import SwiftUI
import AppKit
import UniformTypeIdentifiers

struct InstallView: View {
    @EnvironmentObject var model: AppModel
    var openBoot: () -> Void = {}

    @State private var confirmReset = false
    @State private var confirmRestore = false
    @State private var selectedIPSW: URL?
    @State private var stackExpanded = false
    @State private var expandedStepIDs: Set<String> = []

    /// Every step counts; a repeatable phone boot counts as done once it has run (it can always run again).
    private var counted: [InstallStep] { model.steps }
    var doneCount: Int { counted.filter { $0.state == .done || ($0.repeatable && $0.lastRun != nil) }.count }

    /// The step shown in the main card: a running step, else the first failure, else the next pending step.
    private var focused: (index: Int, step: InstallStep)? {
        let steps = model.steps
        if let i = steps.firstIndex(where: { $0.state == .running }) { return (i, steps[i]) }
        if let i = steps.firstIndex(where: { isFailed($0) }) { return (i, steps[i]) }
        if let next = model.nextStep, let i = steps.firstIndex(where: { $0.id == next.id }) { return (i, steps[i]) }
        return nil
    }

    private var focusedID: String? { focused?.step.id }

    var body: some View {
        Screen(title: "Install", subtitle: "One-time setup for \(model.target.version). Every step that changes the phone asks first.") {
            if !model.problems.isEmpty { ProblemsCard() }
            if model.phonePasscode == true {
                Card {
                    Label {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Turn off the passcode on iOS 15.8.8 first").font(.headline)
                            Text("Settings → Touch ID & Passcode → Turn Passcode Off. The install writes to the phone's data, which a passcode keeps locked. You can set a passcode again on iOS 16 after the first boot.")
                                .font(.callout).foregroundStyle(.secondary)
                        }
                    } icon: {
                        Image(systemName: "lock.fill").foregroundStyle(Theme.warn)
                    }
                }
                .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(Theme.warn.opacity(0.6), lineWidth: 1.5))
            }
            if let waiting = model.waitingForDFUStep {
                Card {
                    HStack(alignment: .center, spacing: 12) {
                        Image(systemName: "hand.tap.fill")
                            .font(.title2)
                            .foregroundStyle(Theme.accent)
                        VStack(alignment: .leading, spacing: 3) {
                            Text("Put your iPhone in DFU mode")
                                .font(.headline)
                            Text("Next: \(waiting). \(model.dfuTiming.summary). It continues automatically once DFU is detected.")
                                .font(.callout)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        Button("Cancel") { model.cancelDFUWait() }
                            .buttonStyle(.bordered)
                    }
                }
                .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(Theme.accent.opacity(0.6), lineWidth: 1.5))
                .transition(.opacity.combined(with: .move(edge: .top)))
            }

            if let focused {
                CurrentStepCard(number: focused.index + 1, total: model.steps.count, step: focused.step,
                                doneCount: doneCount, counted: counted.count)
                    .id(focused.step.id)
                    .transition(.opacity.combined(with: .move(edge: .bottom)))
            } else {
                SetupCompleteCard(openBoot: openBoot, showSteps: { toggleStack(expanded: true) })
                    .transition(.opacity.combined(with: .move(edge: .bottom)))
            }

            stepsStack

            if let notice = model.notice {
                Card {
                    HStack(alignment: .top, spacing: 12) {
                        Image(systemName: "info.circle.fill")
                            .font(.title2)
                            .foregroundStyle(Theme.accent)
                        Text(notice)
                            .font(.callout)
                        Spacer(minLength: 8)
                        Button("OK") { model.notice = nil }
                            .buttonStyle(.bordered)
                    }
                }
                .transition(.opacity)
            }

            VStack(alignment: .leading, spacing: 10) {
                ProgressStrip(action: "restore-stock")
                HStack(spacing: 12) {
                    Button("Restore to stock 15.8.8…") {
                        prepareRestoreSheet()
                        confirmRestore = true
                    }
                        .buttonStyle(.bordered)
                        .disabled(model.busy)
                    Spacer()
                    Button("Start over (after a restore)…") { confirmReset = true }
                        .buttonStyle(.link).font(.caption)
                        .disabled(model.busy)
                }
            }
            .confirmationDialog("Start the setup over?", isPresented: $confirmReset) {
                Button("Start over") { model.resetPhoneSteps() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("Use this after restoring the iPhone to iOS 15.8.8. The app forgets this phone's setup progress (a copy is saved) and keeps the firmware and kernel work. Nothing on the phone changes.")
            }

            Card {
                Label("Needs an iPhone 6s Plus (iPhone8,2) on a freshly restored, activated iOS 15.8.8 with no passcode. Your saved blobs are never touched.",
                      systemImage: "checklist")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
        .animation(.spring(response: 0.32, dampingFraction: 0.85), value: focusedID)
        .animation(.easeInOut(duration: 0.25), value: model.notice)
        .animation(.easeInOut(duration: 0.25), value: model.activeAction)
        .onChange(of: focusedID) { _, id in
            if let id { expandedStepIDs.remove(id) }
        }
        .sheet(isPresented: $confirmRestore) {
            RestoreStockSheet(ipsw: $selectedIPSW) {
                confirmRestore = false
                model.restoreStock(ipswPath: selectedIPSW?.path)
            } onCancel: {
                confirmRestore = false
            }
        }
    }

    /// Prefills the restore sheet with the usual local 15.8.8 IPSW when it is already in ~/Plusra1n.
    /// A previously chosen file is kept if it still exists.
    private func prepareRestoreSheet() {
        if let selectedIPSW, FileManager.default.fileExists(atPath: selectedIPSW.path) { return }
        let fallback = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Plusra1n/inputs/ipsw/iPhone_5.5_15.8.8_19H422_Restore.ipsw")
        selectedIPSW = FileManager.default.fileExists(atPath: fallback.path) ? fallback : nil
    }

    private var stepsStack: some View {
        let others = Array(model.steps.enumerated()).filter { $0.element.id != focusedID }
        return StackedCards(expanded: stackExpanded, peekCount: min(2, max(others.count, 0))) {
            Button { toggleStack() } label: {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("All steps · \(doneCount) of \(counted.count) completed")
                            .font(.headline)
                        Text(stackSubtitle).font(.callout).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Image(systemName: "chevron.down")
                        .font(.callout.weight(.semibold))
                        .foregroundStyle(.secondary)
                        .rotationEffect(.degrees(stackExpanded ? 180 : 0))
                }
                .padding(.horizontal, 16).padding(.vertical, 14)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("All steps")
            .accessibilityHint(stackExpanded ? "Collapse the step list" : "Show every other step")
        } content: {
            VStack(spacing: 0) {
                Divider()
                ForEach(others, id: \.element.id) { index, step in
                    MinimizedStepRow(
                        number: index + 1,
                        step: step,
                        expanded: expandedStepIDs.contains(step.id),
                        toggle: { toggleRow(step.id) }
                    )
                    if index != others.last?.offset { Divider().padding(.leading, 56) }
                }
            }
            .transition(.opacity.combined(with: .move(edge: .top)))
        }
    }

    private var stackSubtitle: String {
        let failed = model.steps.filter(isFailed).count
        let remaining = counted.count - doneCount
        if !stackExpanded {
            if failed > 0 { return failed == 1 ? "1 step failed — tap to review" : "\(failed) steps failed — tap to review" }
            if remaining == 0 { return "Tap to review every step" }
            return remaining == 1 ? "1 setup step left" : "\(remaining) setup steps left"
        }
        return "Tap a step to inspect or run it"
    }

    private func toggleStack(expanded: Bool? = nil) {
        withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
            stackExpanded = expanded ?? !stackExpanded
        }
    }

    private func toggleRow(_ id: String) {
        withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
            if expandedStepIDs.contains(id) { expandedStepIDs.remove(id) }
            else { expandedStepIDs.insert(id) }
        }
    }
}

struct CurrentStepCard: View {
    @EnvironmentObject var model: AppModel
    let number: Int
    let total: Int
    let step: InstallStep
    let doneCount: Int
    let counted: Int

    private var running: Bool { step.state == .running }

    private var continueButton: some View {
        Button(action: model.continueSetup) {
            Text(model.busy ? "Working…" : "Continue setup").frame(minWidth: 120)
        }
        .controlSize(.large)
        .disabled(model.busy)
        .help("Runs every remaining step in order. Steps that change the phone still ask first.")
    }
    private var failed: Bool { isFailed(step) }

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("Step \(number) of \(total)")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(Theme.accent)
                    Text("·")
                        .foregroundStyle(.tertiary)
                    Text("\(doneCount) of \(counted) done")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    Spacer()
                    if step.needsPhone { Pill(text: "Phone", color: Theme.accent) }
                }

                HStack(alignment: .center, spacing: 12) {
                    StepBadge(number: number, step: step, size: 32)
                    Text(step.title).font(.title2.weight(.semibold))
                    Spacer(minLength: 0)
                }

                Text(step.detail).font(.callout).foregroundStyle(.secondary)

                if case .failed(let message) = step.state {
                    Text(message).font(.callout).foregroundStyle(Theme.bad)
                }

                if let when = step.lastRun {
                    Text(step.repeatable ? "Last run \(when.formatted(.relative(presentation: .named)))"
                                         : "Done \(when.formatted(.relative(presentation: .named)))")
                        .font(.caption).foregroundStyle(.secondary)
                        .help("Engine command: run.sh \(step.id)")
                }

                if running { ProgressStrip(action: step.id) }

                // The seamless path leads: "Continue setup" runs every remaining step in order. After a failure the
                // red retry of this step leads instead.
                let continueFirst = model.nextStep != nil && !failed
                HStack(spacing: 10) {
                    if continueFirst { continueButton.buttonStyle(.borderedProminent).tint(Theme.accent) }
                    Button {
                        model.runStep(step)
                    } label: {
                        HStack(spacing: 8) {
                            if running { ProgressView().controlSize(.small) }
                            Text(running ? "Working…" : (continueFirst ? "Only this step" : stepActionLabel(step)))
                        }
                        .frame(minWidth: 96)
                    }
                    .modifier(StepButtonStyle(prominent: !continueFirst, tint: failed ? Theme.bad : Theme.accent))
                    .controlSize(.large)
                    .disabled(model.busy || running)
                    if !continueFirst && model.nextStep != nil { continueButton.buttonStyle(.bordered) }
                    Spacer(minLength: 0)
                }
            }
        }
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .strokeBorder(running ? Theme.accent.opacity(0.55) : (failed ? Theme.bad.opacity(0.5) : Color.clear),
                              lineWidth: running || failed ? 1.5 : 0)
        )
    }
}

private struct StepButtonStyle: ViewModifier {
    let prominent: Bool
    let tint: Color
    func body(content: Content) -> some View {
        if prominent { content.buttonStyle(.borderedProminent).tint(tint) } else { content.buttonStyle(.bordered) }
    }
}

struct SetupCompleteCard: View {
    var openBoot: () -> Void
    var showSteps: () -> Void

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 12) {
                    Image(systemName: "checkmark.circle.fill")
                        .font(.system(size: 32))
                        .foregroundStyle(Theme.good)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("All steps complete").font(.title2.weight(.semibold))
                        Text("Everything is set up. Boot from the Boot screen.")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }
                HStack(spacing: 10) {
                    Button("Open Boot", action: openBoot)
                        .buttonStyle(.borderedProminent)
                        .tint(Theme.accent)
                        .controlSize(.large)
                    Button("Show all steps", action: showSteps)
                        .buttonStyle(.bordered)
                        .controlSize(.large)
                    Spacer(minLength: 0)
                }
            }
        }
    }
}

struct MinimizedStepRow: View {
    @EnvironmentObject var model: AppModel
    let number: Int
    let step: InstallStep
    let expanded: Bool
    let toggle: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button(action: toggle) {
                HStack(spacing: 12) {
                    StepBadge(number: number, step: step, size: 26)
                    Text("\(number)")
                        .font(.caption.monospacedDigit().weight(.semibold))
                        .foregroundStyle(.secondary)
                        .frame(width: 18, alignment: .center)
                    Text(step.title).fontWeight(.medium).lineLimit(1)
                    Spacer(minLength: 8)
                    Pill(text: stepStatusLabel(step), color: stepStatusColor(step))
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if expanded {
                VStack(alignment: .leading, spacing: 6) {
                    Text(step.detail).font(.callout).foregroundStyle(.secondary)
                    if case .failed(let message) = step.state {
                        Text(message).font(.callout).foregroundStyle(Theme.bad)
                    }
                    if step.state == .running { ProgressStrip(action: step.id) }
                    HStack(spacing: 10) {
                        if let when = step.lastRun {
                            Text(step.repeatable ? "Last run \(when.formatted(.relative(presentation: .named)))"
                                                 : "Done \(when.formatted(.relative(presentation: .named)))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        Button(stepActionLabel(step)) { model.runStep(step) }
                            .disabled(model.busy || step.state == .running)
                            .opacity(step.state == .done ? 0.7 : 1)
                    }
                }
                .padding(.leading, 56)
                .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }
}

struct StepBadge: View {
    let number: Int
    let step: InstallStep
    var size: CGFloat = 26

    var body: some View {
        Group {
            switch step.state {
            case .pending where step.repeatable && step.lastRun != nil:
                Image(systemName: "arrow.clockwise.circle.fill")
                    .font(size > 28 ? .title : .title2)
                    .foregroundStyle(Theme.accent.opacity(0.85))
                    .help("Boots are repeated every time; this one has run before.")
            case .pending:
                Text("\(number)").font(.callout.weight(.semibold)).foregroundStyle(.secondary)
                    .frame(width: size, height: size)
                    .background(Circle().strokeBorder(.quaternary))
            case .running:
                ProgressView().controlSize(.small)
            case .done:
                Image(systemName: "checkmark.circle.fill")
                    .font(size > 28 ? .title : .title2)
                    .foregroundStyle(Theme.good)
            case .failed:
                Image(systemName: "xmark.circle.fill")
                    .font(size > 28 ? .title : .title2)
                    .foregroundStyle(Theme.bad)
            }
        }
        .frame(width: size, height: size)
    }
}

private func isFailed(_ step: InstallStep) -> Bool {
    if case .failed = step.state { return true }
    return false
}

private func stepActionLabel(_ step: InstallStep) -> String {
    switch step.state {
    case .failed: return "Retry"
    case .done: return "Run again"
    default: return step.repeatable && step.lastRun != nil ? "Run again" : "Run"
    }
}

private func stepStatusLabel(_ step: InstallStep) -> String {
    switch step.state {
    case .running: return "Running"
    case .done: return "Done"
    case .failed: return "Failed"
    case .pending where step.repeatable && step.lastRun != nil: return "Ran"
    case .pending: return "Pending"
    }
}

private func stepStatusColor(_ step: InstallStep) -> Color {
    switch step.state {
    case .running: return Theme.accent
    case .done: return Theme.good
    case .failed: return Theme.bad
    case .pending where step.repeatable && step.lastRun != nil: return Theme.accent
    case .pending: return .secondary
    }
}

/// Confirmation sheet for Restore to stock 15.8.8: pick a local IPSW, or fall back to Apple's latest.
private struct RestoreStockSheet: View {
    @Binding var ipsw: URL?
    var onRestore: () -> Void
    var onCancel: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .font(.system(size: 30))
                    .foregroundStyle(Color.red)
                Text("Restore iPhone to stock iOS 15.8.8?")
                    .font(.title2.weight(.semibold))
            }
            Text("This erases the iPhone and installs stock iOS 15.8.8. After the restore, walk through Setup Assistant to the Home Screen with no passcode before starting Plusra1n.")
                .font(.body)

            VStack(alignment: .leading, spacing: 8) {
                Text("Firmware").font(.headline)
                if let ipsw {
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: "doc.fill")
                            .foregroundStyle(Theme.accent)
                            .padding(.top, 2)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(ipsw.lastPathComponent)
                                .font(.body.weight(.medium))
                                .textSelection(.enabled)
                            Text(ipsw.deletingLastPathComponent().path)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .textSelection(.enabled)
                                .lineLimit(2)
                                .truncationMode(.middle)
                        }
                        Spacer(minLength: 8)
                    }
                    Button("Use Apple's latest") { self.ipsw = nil }
                        .buttonStyle(.link)
                        .font(.callout)
                } else {
                    Text("No local IPSW selected (will download latest 15.8.8 from Apple)")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                Button("Choose IPSW…") { chooseIPSW() }
                    .buttonStyle(.bordered)
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(.quaternary))

            HStack {
                Spacer()
                Button("Cancel", role: .cancel, action: onCancel)
                    .keyboardShortcut(.cancelAction)
                Button("Restore iPhone", role: .destructive, action: onRestore)
                    .buttonStyle(.borderedProminent)
                    .tint(.red)
            }
        }
        .padding(24)
        .frame(width: 520)
        .interactiveDismissDisabled()
    }

    /// Opens a file picker that always lets the user choose a `.ipsw` (never greyed out).
    private func chooseIPSW() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.title = "Choose IPSW"
        panel.prompt = "Choose"
        panel.allowsOtherFileTypes = true
        // Also allow .item / .data so an unrecognized .ipsw is never greyed out.
        var types: [UTType] = [.item, .data]
        if let ipswType = UTType(filenameExtension: "ipsw") {
            types.insert(ipswType, at: 0)
        }
        panel.allowedContentTypes = types
        if let dir = ipsw?.deletingLastPathComponent(), FileManager.default.fileExists(atPath: dir.path) {
            panel.directoryURL = dir
        } else {
            let home = FileManager.default.homeDirectoryForCurrentUser
            let candidates = [
                home.appendingPathComponent("Plusra1n/inputs/ipsw"),
                home.appendingPathComponent("Downloads"),
            ]
            panel.directoryURL = candidates.first { FileManager.default.fileExists(atPath: $0.path) }
        }
        if panel.runModal() == .OK, let url = panel.url {
            ipsw = url
        }
    }
}
