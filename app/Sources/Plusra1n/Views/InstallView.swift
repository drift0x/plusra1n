import SwiftUI

struct InstallView: View {
    @EnvironmentObject var model: AppModel
    @State private var confirmReset = false

    private var counted: [InstallStep] { model.steps.filter { !$0.repeatable } }
    var doneCount: Int { counted.filter { $0.state == .done }.count }

    var body: some View {
        Screen(title: "Install", subtitle: "One-time setup for \(model.target.version). Every step that changes the phone asks first.") {
            Card {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(doneCount) of \(counted.count) setup steps done").font(.headline)
                            Text(model.nextStep.map { "Next: \($0.title)" } ?? "Everything is set up. Boot from the Boot screen.")
                                .font(.callout).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if model.nextStep != nil {
                            Button(model.busy ? "Working…" : "Continue setup", action: model.continueSetup)
                                .buttonStyle(.borderedProminent).tint(Theme.accent)
                                .disabled(model.busy)
                        }
                    }
                    if let waiting = model.waitingForDFUStep {
                        Label("Next: \(waiting). Put the iPhone in DFU (\(model.dfuTiming.summary)). It continues by itself.",
                              systemImage: "hand.tap")
                            .font(.callout).foregroundStyle(Theme.accent)
                    }
                    ProgressView(value: Double(doneCount), total: Double(max(counted.count, 1))).tint(Theme.accent)
                        .animation(.easeInOut(duration: 0.3), value: doneCount)
                    HStack {
                        Spacer()
                        Button("Start over (after a restore)…") { confirmReset = true }
                            .buttonStyle(.link).font(.caption)
                            .disabled(model.busy)
                    }
                }
            }
            .confirmationDialog("Start the setup over?", isPresented: $confirmReset) {
                Button("Start over") { model.resetPhoneSteps() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("Use this after restoring the iPhone to iOS 15.8.8. The app forgets this phone's setup progress (a copy is saved) and keeps the firmware and kernel work. Nothing on the phone changes.")
            }

            Card(padding: 0) {
                VStack(spacing: 0) {
                    ForEach(Array(model.steps.enumerated()), id: \.element.id) { index, step in
                        StepRow(number: index + 1, step: step)
                        if index < model.steps.count - 1 { Divider().padding(.leading, 56) }
                    }
                }
            }

            Card {
                Label("Needs an iPhone 6s Plus (A1634 · iPhone8,2) on a freshly restored, activated iOS 15.8.8 with no passcode. Your saved blobs are never touched.",
                      systemImage: "checklist")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }
}

struct StepRow: View {
    @EnvironmentObject var model: AppModel
    let number: Int
    let step: InstallStep

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            badge.frame(width: 26, height: 26)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text(step.title).fontWeight(.semibold)
                    if step.needsPhone { Pill(text: "Phone", color: Theme.accent) }
                }
                Text(step.detail).font(.callout).foregroundStyle(.secondary)
                if case .failed(let message) = step.state {
                    Text(message).font(.callout).foregroundStyle(Theme.bad)
                }
                if step.state == .running { ProgressStrip(action: step.id) }
                HStack(spacing: 10) {
                    Text("run.sh \(step.id)").font(.caption.monospaced()).foregroundStyle(.tertiary)
                    if let when = step.lastRun {
                        Text(step.repeatable ? "Last run \(when.formatted(.relative(presentation: .named)))"
                                             : "Done \(when.formatted(.relative(presentation: .named)))")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            Spacer()
            Button(label) { model.runStep(step) }
                .disabled(model.busy || step.state == .running)
                .opacity(step.state == .done ? 0.7 : 1)
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
        .animation(.easeInOut(duration: 0.25), value: step.state)
    }

    private var label: String {
        switch step.state {
        case .failed: return "Retry"
        case .done: return "Run again"
        default: return step.repeatable && step.lastRun != nil ? "Run again" : "Run"
        }
    }

    @ViewBuilder var badge: some View {
        switch step.state {
        case .pending where step.repeatable && step.lastRun != nil:
            Image(systemName: "arrow.clockwise.circle.fill").font(.title2).foregroundStyle(Theme.accent.opacity(0.85))
                .help("Boots are repeated every time; this one has run before.")
        case .pending:
            Text("\(number)").font(.callout.weight(.semibold)).foregroundStyle(.secondary)
                .frame(width: 26, height: 26).background(Circle().strokeBorder(.quaternary))
        case .running:
            ProgressView().controlSize(.small)
        case .done:
            Image(systemName: "checkmark.circle.fill").font(.title2).foregroundStyle(Theme.good)
        case .failed:
            Image(systemName: "xmark.circle.fill").font(.title2).foregroundStyle(Theme.bad)
        }
    }
}
