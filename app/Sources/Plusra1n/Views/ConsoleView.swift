import AppKit
import SwiftUI

/// Colours for console lines: panics red, SEP lines in the accent colour, a cut-off last line amber.
enum ConsoleStyle {
    static func color(_ line: ConsoleLine) -> Color {
        switch line.kind {
        case .status: return .secondary
        case .partial: return Theme.warn
        case .kernel:
            let lower = line.text.lowercased()
            if lower.contains("panic") { return Theme.bad }
            if line.text.contains("SEP") { return Theme.accent }
            return .primary
        }
    }

    static let time: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss"
        return formatter
    }()
}

struct ConsoleStatePill: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        switch model.consoleState {
        case .live: Pill(text: "Live", color: Theme.good)
        case .waiting: Pill(text: model.consoleLoss == nil ? "Waiting for the phone" : "Stopped answering", color: model.consoleLoss == nil ? Theme.warn : Theme.bad)
        case .off: Pill(text: "Off", color: .secondary)
        }
    }
}

/// Shown when the phone stopped answering: the time and the last line it sent.
struct ConsoleLossBanner: View {
    let loss: ConsoleLoss

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Label("The phone stopped answering at \(ConsoleStyle.time.string(from: loss.date))", systemImage: "bolt.horizontal.circle")
                .font(.callout.weight(.semibold))
            if !loss.lastLine.isEmpty {
                Text("Last line: \(loss.lastLine)").font(.caption.monospaced()).textSelection(.enabled)
            }
        }
        .foregroundStyle(Theme.bad)
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.bad.opacity(0.10), in: RoundedRectangle(cornerRadius: 10))
    }
}

struct ConsoleLineRow: View {
    let line: ConsoleLine
    var showTime = true

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            if showTime { Text(ConsoleStyle.time.string(from: line.date)).foregroundStyle(.tertiary) }
            Text(line.kind == .partial ? line.text + "  ⟨cut off⟩" : line.text)
                .foregroundStyle(ConsoleStyle.color(line))
                .italic(line.kind != .kernel)
                .textSelection(.enabled)
        }
        .font(.caption.monospaced())
    }
}

/// Full live console: everything the phone printed, with search, follow and save.
struct ConsoleView: View {
    @EnvironmentObject var model: AppModel
    @State private var filter = ""
    @State private var follow = true

    private var shown: [ConsoleLine] {
        filter.isEmpty ? model.console : model.console.filter { $0.text.localizedCaseInsensitiveContains(filter) }
    }

    var body: some View {
        VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 10) {
                    Text("Console").font(.title2.weight(.bold))
                    ConsoleStatePill()
                    Spacer()
                    if model.consoleRunning {
                        Button("Stop", action: model.stopConsole)
                    } else {
                        Button("Start", action: model.startConsole).buttonStyle(.borderedProminent).tint(Theme.accent)
                    }
                    Button("Copy all") {
                        let text = model.console.map { "\(ConsoleStyle.time.string(from: $0.date))  \($0.text)" }.joined(separator: "\n")
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(text, forType: .string)
                    }
                    Button("Show file") {
                        if let path = model.consoleFile {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
                        }
                    }
                    .disabled(model.consoleFile == nil)
                    .help(model.consoleFile ?? "Saved once the console starts")
                    Button("Clear") { model.console.removeAll() }
                }
                Text("The phone's own text (its kernel log, what scrolls on its screen), live over USB. It starts by itself after a boot. Anything the phone prints after USB drops, like a panic message, can't reach the Mac.")
                    .font(.callout).foregroundStyle(.secondary)
                if case .file(let url) = model.consoleSource {
                    Label("Showing \(url.lastPathComponent), a session saved by the engine (from the terminal or an earlier run). New lines appear as they're written.",
                          systemImage: "doc.text.magnifyingglass")
                        .font(.caption).foregroundStyle(.secondary)
                }
                if let loss = model.consoleLoss { ConsoleLossBanner(loss: loss) }
                HStack {
                    TextField("Filter (e.g. SEP, panic)", text: $filter).textFieldStyle(.roundedBorder).frame(maxWidth: 320)
                    Toggle("Follow", isOn: $follow).toggleStyle(.checkbox)
                    Spacer()
                    Text("\(model.console.count) lines").font(.caption).foregroundStyle(.secondary)
                }
            }
            .padding(16)
            Divider()
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        if model.console.isEmpty {
                            Text("Nothing yet. Boot a ramdisk, or press Start once the phone has booted.")
                                .foregroundStyle(.secondary)
                        }
                        ForEach(shown) { line in ConsoleLineRow(line: line).id(line.id) }
                    }
                    .padding(16)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .onChange(of: model.console.count) { _, _ in
                    if follow, let last = shown.last { proxy.scrollTo(last.id, anchor: .bottom) }
                }
            }
        }
    }
}

/// Boot screen: the last few console lines while a console session runs (or just lost contact).
struct LiveConsoleCard: View {
    @EnvironmentObject var model: AppModel
    var openConsole: () -> Void

    var body: some View {
        if model.consoleState != .off || model.consoleLoss != nil {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 8) {
                        Image(systemName: "terminal").foregroundStyle(Theme.accent)
                        Text("Phone console").font(.headline)
                        ConsoleStatePill()
                        Spacer()
                        Button("Open", action: openConsole).buttonStyle(.link)
                    }
                    if let loss = model.consoleLoss { ConsoleLossBanner(loss: loss) }
                    let recent = model.console.filter { $0.kind != .status }.suffix(10)
                    if recent.isEmpty {
                        Text(model.consoleState == .waiting ? "Waiting for the phone to answer over USB…" : "No lines yet.")
                            .font(.callout).foregroundStyle(.secondary)
                    } else {
                        VStack(alignment: .leading, spacing: 2) {
                            ForEach(Array(recent)) { line in ConsoleLineRow(line: line, showTime: false).lineLimit(1) }
                        }
                    }
                }
            }
        }
    }
}
