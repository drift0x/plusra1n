import AppKit
import SwiftUI

@main
struct Plusra1nApp: App {
    @StateObject private var model = AppModel()
    @AppStorage(Updater.experimentalKey) private var experimentalUpdates = false

    /// Experimental Updates: off by default. Turning it on explains what it means first; either way the next check runs.
    private var experimentalBinding: Binding<Bool> {
        Binding(get: { experimentalUpdates }, set: { on in
            if on {
                let alert = NSAlert()
                alert.messageText = "Turn on experimental updates?"
                alert.informativeText = "Experimental builds are unproven test builds (for example the iOS 17 work). They may not boot "
                    + "and are not for everyday use. You can turn this off any time and update back to the normal build."
                alert.addButton(withTitle: "Turn On")
                alert.addButton(withTitle: "Cancel")
                guard alert.runModal() == .alertFirstButtonReturn else { return }
            }
            experimentalUpdates = on
            Task { await model.updater.check() }
        })
    }

    var body: some Scene {
        WindowGroup("Plusra1n") {
            RootView()
                .environmentObject(model)
                .frame(minWidth: 900, minHeight: 620)
        }
        .windowToolbarStyle(.unified)
        .commands {
            CommandGroup(after: .appInfo) {
                Button("Check for Updates…") { Task { await model.updater.check() } }
                    .disabled(model.updater.phase != .idle)
                Toggle("Experimental Updates", isOn: experimentalBinding)
                    .disabled(model.updater.phase != .idle)
            }
        }
    }
}

enum AppSection: String, CaseIterable, Identifiable {
    // Install first: a new user sets up before Boot does anything.
    case install = "Install", boot = "Boot", dfu = "DFU guide", extras = "Extras", research = "Research", console = "Console", log = "Log"
    var id: String { rawValue }

    var symbol: String {
        switch self {
        case .boot: return "power"
        case .dfu: return "hand.point.up.left"
        case .install: return "square.and.arrow.down"
        case .extras: return "puzzlepiece.extension"
        case .research: return "flask"
        case .console: return "terminal"
        case .log: return "text.alignleft"
        }
    }
}

struct RootView: View {
    @EnvironmentObject var model: AppModel
    // PLUSRA1N_SECTION=install (etc.) opens a screen directly: used for screenshots during development.
    // Otherwise it opens on Install until setup is complete, then on Boot.
    @State private var section: AppSection? = ProcessInfo.processInfo.environment["PLUSRA1N_SECTION"]
        .flatMap { name in AppSection.allCases.first { $0.rawValue.lowercased().hasPrefix(name.lowercased()) } }

    var body: some View {
        NavigationSplitView {
            List(selection: $section) {
                ForEach(AppSection.allCases) { item in
                    Label(item.rawValue, systemImage: item.symbol).tag(item)
                }
            }
            .safeAreaInset(edge: .bottom) { SidebarFooter() }
            .navigationSplitViewColumnWidth(min: 190, ideal: 210)
        } detail: {
            detail
                .safeAreaInset(edge: .top, spacing: 0) { UpdateBanner(updater: model.updater) }
                .toolbar {
                    if model.busy {
                        ToolbarItem(placement: .primaryAction) {
                            Button { model.stopRunning() } label: { Label("Stop", systemImage: "stop.circle") }
                                .help("Stop the running step. The phone is left as it is; run the step again to continue.")
                        }
                    }
                }
        }
        .onChange(of: model.progressLoaded) { _, loaded in
            if loaded && section == nil { section = model.nextStep == nil ? .boot : .install }
        }
        .sheet(item: Binding(get: { model.prompt }, set: { if $0 == nil && model.prompt != nil { model.answer(nil) } })) { prompt in
            PromptSheet(prompt: prompt)
        }
        .alert("Something went wrong", isPresented: Binding(get: { model.alert != nil }, set: { if !$0 { model.alert = nil } })) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(model.alert ?? "")
        }
    }

    @ViewBuilder private var detail: some View {
        switch section ?? (model.nextStep == nil ? .boot : .install) {
        case .boot: BootView(openDFUGuide: { section = .dfu }, openConsole: { section = .console })
        case .dfu: DFUGuideView()
        case .install: InstallView(openBoot: { section = .boot })
        case .extras: ExtrasView()
        case .research: ResearchView()
        case .console: ConsoleView()
        case .log: LogView()
        }
    }
}

struct SidebarFooter: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            footerHeader
            UpdateCheckButton(updater: model.updater)
        }
        .padding(12)
    }

    private var footerHeader: some View {
        HStack(spacing: 10) {
            Image(systemName: "arrow.up.circle.fill")
                .font(.title)
                .foregroundStyle(Theme.accent)
            VStack(alignment: .leading, spacing: 1) {
                Text("Plusra1n").fontWeight(.bold)
                Text("\(model.target.version) · \(model.target.kind)")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
        }
    }
}
