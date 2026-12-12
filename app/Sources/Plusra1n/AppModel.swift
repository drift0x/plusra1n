import Foundation
import SwiftUI

@MainActor
final class AppModel: ObservableObject {
    @Published var target: PortTarget = PortTarget.all[0]
    @Published var device: DeviceState = .none
    @Published var steps: [InstallStep] = InstallStep.pipeline
    @Published var extras: [Extra] = Extra.all
    @Published var survey: [SurveyRow] = []
    @Published var kernel: (ported: Int, total: Int, held: Int) = (0, 0, 0)
    @Published var log: [LogLine] = []
    @Published var busy = false
    @Published var alert: String?
    /// A non-error note (for example the Finder restore fallback). Shown as an info banner, never as an error alert.
    @Published var notice: String?
    @Published var prompt: EnginePrompt?
    @Published var bootStage: Int?            // index into BootStage.all while a boot runs
    @Published var bootArmed = false
    /// The test whose Mac-side builds (PortTarget.prepare) were made last; another test's builds replace them.
    private var preparedTargetID: String?
    /// Full-system Boot only: off (default) strips `-v` for an Apple logo; on scrolls verbose boot text.
    @Published var verboseBoot: Bool = UserDefaults.standard.bool(forKey: "verboseBoot") {
        didSet { UserDefaults.standard.set(verboseBoot, forKey: "verboseBoot") }
    }
    @Published var appRepair = AppRepairStatus()
    /// Set once the engine's recorded progress has been read (the app then picks Install or Boot to open on).
    @Published var progressLoaded = false
    @Published var ramdisk = RamdiskReadiness()
    /// The running action's progress bar (nil when nothing runs) and which action owns it: a step id, a maintenance
    /// command, "boot", "survey" or "extra:<id>". Views show the bar only for their own action.
    @Published private(set) var progress: StepProgress?
    @Published private(set) var activeAction: String?
    private var tracker = ProgressTracker(title: "")

    /// Ask the engine whether a ramdisk repair can run (skipped while another command is running).
    func checkRamdisk() async {
        guard !busy else { return }
        if ramdisk.state == .unknown { ramdisk.state = .checking }
        let result = await backend.ramdiskReadiness(target: target, expect: "target")
        if !busy { ramdisk = result }
    }
    @Published var problems: [String] = []
    /// iOS 15 phone with a passcode: the install can't write to its (shared) data, so the Install screen says so first.
    @Published var phonePasscode: Bool?
    private var passcodeCheckedAt = Date.distantPast
    nonisolated static let rosettaProblem = "Rosetta isn't installed. Some of Plusra1n's tools need it on Apple Silicon."
    @Published var installingRosetta = false

    /// Installs Rosetta with Apple's own installer; macOS asks for an administrator password.
    func installRosetta() {
        guard !installingRosetta else { return }
        installingRosetta = true
        append("Installing Rosetta (macOS will ask for your password)…", .info)
        Task {
            let ok = await Task.detached { () -> Bool in
                let script = "do shell script \"/usr/sbin/softwareupdate --install-rosetta --agree-to-license\" with administrator privileges"
                var error: NSDictionary?
                NSAppleScript(source: script)?.executeAndReturnError(&error)
                return error == nil
            }.value
            installingRosetta = false
            append(ok ? "Rosetta installed." : "Rosetta wasn't installed (cancelled or failed). Try again from the Install screen.", ok ? .success : .error)
            problems = await backend.problems()
        }
    }
    /// Live phone console (kernel log over USB SSH): lines, state, the last loss of contact, and the saved file.
    @Published var console: [ConsoleLine] = []
    @Published var consoleState: ConsoleState = .off
    @Published var consoleLoss: ConsoleLoss?
    @Published var consoleFile: String?
    private var consoleTask: Task<Void, Never>?
    /// Where the Console's lines come from (the app's own session, or the newest session file on disk).
    @Published var consoleSource: ConsoleSource = .none
    private var follower: Task<Void, Never>?
    private var followedURL: URL?
    private var followedOffset: UInt64 = 0
    private var followLeftover = Data()
    static let consoleLimit = 20_000
    /// The last state the phone was seen in (not .none). When it vanishes (frozen after a boot, or mid-DFU), this
    /// still tells which DFU timing fits.
    @Published var lastSeen: DeviceState = AppModel.storedLastSeen() {
        didSet { UserDefaults.standard.set(AppModel.key(lastSeen), forKey: "lastSeenDevice") }
    }

    /// Kept across launches: open the app while the phone is frozen and it still knows where it was.
    private static func key(_ state: DeviceState) -> String {
        switch state {
        case .recovery: return "recovery"
        case .dfu, .booting: return "dfu"
        case .normal: return "normal"
        case .none: return "none"
        }
    }

    private static func storedLastSeen() -> DeviceState {
        switch UserDefaults.standard.string(forKey: "lastSeenDevice") {
        case "recovery": return .recovery
        case "dfu": return .dfu
        case "normal": return .normal(name: "iPhone", version: "")
        default: return .none
        }
    }
    /// The DFU timing for the phone as it is now: live state if visible, else the last state seen.
    var dfuTiming: DFUTiming {
        switch device == .none ? lastSeen : device {
        case .recovery, .dfu, .booting: return .fromRecovery   // frozen after our boot or in Recovery
        default: return .fromNormal
        }
    }    // startup check; empty = all good (nothing shown)          // Boot pressed before DFU: boots by itself once DFU shows up
    private var attestationsAccepted = false
    private var promptReply: CheckedContinuation<String?, Never>?
    /// The user dismissed a confirmation during the current action: its failure is a cancel, not an error.
    private var promptCancelled = false
    /// The board the step list was last loaded for (progress lives in a per-board folder).
    private var loadedBoard: String?

    let backend: Plusra1nBackend
    /// One-click self-update from GitHub releases (see Updater.swift).
    let updater = Updater()
    private var polling: Task<Void, Never>?

    init(backend: Plusra1nBackend = AppModel.defaultBackend()) {
        self.backend = backend
        updater.isBusy = { [weak self] in self.map { $0.busy || $0.bootArmed } ?? false }
        (backend as? RunShBackend)?.prompter = { [weak self] prompt in await self?.ask(prompt) }
        polling = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refreshDevice()
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
        if !(backend is MockBackend) {
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: 3_000_000_000)   // let the window settle; offline stays silent
                self?.updater.checkOnLaunch()
            }
        }
        Task { await refreshTarget(); problems = await backend.problems() }
        // Quitting stops the console engine (it also exits by itself if the app disappears).
        NotificationCenter.default.addObserver(forName: NSApplication.willTerminateNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.stopConsole() }
        }
        // Show console sessions started anywhere (terminal included) whenever the app isn't running its own.
        follower = Task { [weak self] in
            while !Task.isCancelled {
                self?.followConsoleFiles()
                try? await Task.sleep(nanoseconds: 500_000_000)
            }
        }
        // Development only: PLUSRA1N_DEMO_STATE=console starts the console at launch (either backend; read-only).
        if ProcessInfo.processInfo.environment["PLUSRA1N_DEMO_STATE"] == "console" { startConsole() }
        // Development only (screenshots, mock backend): PLUSRA1N_DEMO_STATE=armed|booting
        if backend is MockBackend, let demo = ProcessInfo.processInfo.environment["PLUSRA1N_DEMO_STATE"] {
            if demo == "armed" { bootArmed = true }
            if demo == "booting" { bootStage = 2; busy = true }
        }
    }

    var isMock: Bool { backend is MockBackend }

    /// The real engine when a Plusra1n checkout is found (and PLUSRA1N_MOCK is unset); otherwise the UI preview.
    nonisolated static func defaultBackend() -> Plusra1nBackend {
        if ProcessInfo.processInfo.environment["PLUSRA1N_MOCK"] == nil, let root = EngineLocator.root() {
            return RunShBackend(root: root)
        }
        return MockBackend()
    }

    /// Every engine line comes through here: command lines move the boot progress, the rest go to the Log.
    func receive(_ line: LogLine) {
        if bootStage != nil, let index = BootStage.all.lastIndex(where: { stage in stage.markers.contains { line.text.contains($0) } }),
           index > (bootStage ?? -1) {
            withAnimation(.easeInOut(duration: 0.25)) { bootStage = index }
            if activeAction == "boot" {
                tracker.setStage(index: index, total: BootStage.all.count, label: BootStage.all[index].title)
                publishProgress()
            }
        }
        if activeAction != nil, line.tone != .error {
            tracker.ingest(line.text, isCommand: line.tone == .trace)
            publishProgress()
        }
        if line.tone != .trace && !ProgressTracker.isTransient(line.text) { log.append(line) }
    }

    // MARK: progress bar

    /// The progress of `action` while it runs; nil otherwise (so its bar disappears by itself).
    func activeProgress(for actions: [String]) -> StepProgress? {
        guard let activeAction, actions.contains(activeAction) else { return nil }
        return progress
    }

    private func beginAction(_ id: String, title: String) {
        tracker = ProgressTracker(title: title)
        activeAction = id
        withAnimation(.easeInOut(duration: 0.25)) { progress = tracker.progress }
    }

    private func publishProgress() {
        guard activeAction != nil, tracker.progress != progress else { return }
        withAnimation(.easeInOut(duration: 0.3)) { progress = tracker.progress }
    }

    /// Ends the bar when its action finishes, however it ends (done, failed or cancelled).
    private func endAction(_ id: String) {
        guard activeAction == id else { return }
        withAnimation(.easeOut(duration: 0.25)) {
            progress = nil
            activeAction = nil
        }
    }

    func acceptAttestations() { attestationsAccepted = true }

    /// Answers what the user's own click already confirmed; asks (with buttons) only for what writes to the phone.
    func ask(_ prompt: EnginePrompt) async -> String? {
        switch prompt.kind {
        case .yesNo:
            append("\(prompt.question) yes (recommended)", .info)
            return "y"
        case .phrase(let phrase):
            let action = ConfirmAction(phrase: phrase)
            if action.automatic { return phrase }
            if action.attestation && attestationsAccepted { return phrase }
        }
        return await withCheckedContinuation { continuation in
            promptReply?.resume(returning: nil)
            promptReply = continuation
            self.prompt = prompt
        }
    }

    func answer(_ text: String?) {
        if text == nil && promptReply != nil { promptCancelled = true }   // the engine will stop with "cancelled"
        prompt = nil
        promptReply?.resume(returning: text)
        promptReply = nil
    }

    func refreshDevice() async {
        // Never poll USB while the engine works: an irecovery query during checkm8 or an upload can break it.
        guard !busy else { return }
        let state = await backend.deviceState()
        if state != device { device = state }
        if state != .none && AppModel.key(state) != AppModel.key(lastSeen) { lastSeen = state }
        if case .normal(_, let version) = state, version.hasPrefix("iOS 15") {
            if Date().timeIntervalSince(passcodeCheckedAt) > 5 {      // the user may turn it off meanwhile
                passcodeCheckedAt = Date()
                let set = await backend.passcodeSet()
                if set != phonePasscode { phonePasscode = set }
            }
        } else if phonePasscode != nil, state != .none {
            phonePasscode = nil
        }
        // First phone seen, or a different 6s Plus board: reload progress and checks from that board's folders.
        if let board = backend.detectedBoard, board != loadedBoard {
            loadedBoard = board
            await refreshTarget()
            problems = await backend.problems()
        }
        if bootArmed && state == .dfu {          // one press: the boot starts by itself when DFU appears
            bootArmed = false
            append("DFU detected. Booting \(target.name).", .success)
            boot()
        }
    }

    func refreshTarget() async {
        kernel = await backend.kernelProgress(target: target)
        await refreshProgress()
        survey = (try? await backend.survey(target: target)) ?? []
    }

    /// Marks install steps from what the engine has recorded, so the list reflects real progress.
    func refreshProgress() async {
        appRepair = await backend.appRepair(target: target)
        let done = await backend.completedStages(target: target)
        for index in steps.indices {
            let ran = done[steps[index].stage]
            steps[index].lastRun = ran
            if steps[index].state == .running { continue }
            if case .failed = steps[index].state { continue }
            steps[index].state = (ran != nil && !steps[index].repeatable) ? .done : .pending
        }
        let installed = await backend.installedExtras(target: target)
        for index in extras.indices { extras[index].enabled = installed.contains(extras[index].id) }
        progressLoaded = true
    }

    func select(_ target: PortTarget) {
        guard target != self.target else { return }
        self.target = target
        steps = InstallStep.pipeline
        ramdisk = RamdiskReadiness()                     // the old version's readiness no longer applies
        append("Switched to \(target.name)", .info)
        Task { await refreshTarget() }
    }

    func append(_ text: String, _ tone: LogLine.Tone) {
        log.append(LogLine(text: text, tone: tone))
    }

    /// The running action (engine command, boot, setup), so Stop can cancel it.
    private var running: Task<Void, Never>?

    /// Stop whatever is running: the engine gets Ctrl-C (closes its USB forward cleanly) and the app is usable again.
    func stopRunning() {
        guard let running else { return }
        append("Stopping…", .warning)
        if prompt != nil { answer(nil) }                 // close a confirmation the stopped engine can't read
        dfuWaitCancelled = true
        running.cancel()
    }

    private func perform(_ work: @MainActor @escaping () async throws -> Void) {
        guard !busy, !updater.isWorking else {
            append(updater.isWorking ? "An app update is in progress; try again after it finishes."
                                     : "Another step is running; try again after it finishes (or press Stop).", .warning)
            return
        }
        busy = true
        promptCancelled = false
        ramdisk = RamdiskReadiness()                     // a running action can change what the phone is running
        running = Task {
            do { try await work() } catch is CancellationError {
                append("Cancelled.", .info)
            } catch where promptCancelled {
                append("Cancelled. Nothing was changed by the step you declined.", .info)
            } catch {
                append(error.localizedDescription, .error)
                alert = error.localizedDescription
            }
            if prompt != nil { answer(nil) }
            promptCancelled = false
            if let id = activeAction { endAction(id) }
            running = nil
            busy = false
            await refreshDevice()
            await refreshProgress()
            problems = await backend.problems()          // e.g. "boot files aren't built" clears after building
        }
    }

    /// One press: boots now if the phone is in DFU, otherwise waits for DFU and then boots by itself.
    func boot() {
        // Refuse up front (before touching the boot progress or the console) when something else is running.
        guard !busy, !updater.isWorking else {
            append(updater.isWorking ? "An app update is in progress; boot after it finishes." : "Another step is running; boot after it finishes.", .warning)
            return
        }
        // Tests that need Mac-side builds (iOS 17 kernels) build first, before DFU is needed; the boot then starts by
        // itself once DFU is there (bootArmed). Rebuilt whenever another such test was built since.
        if !target.prepare.isEmpty && preparedTargetID != target.id && !isMock {
            let wanted = target
            append("Building \(wanted.name) on the Mac first (nothing is sent to the phone).", .info)
            perform { [self] in
                beginAction("prepare", title: "Building \(wanted.name)…")
                defer { endAction("prepare") }
                try await backend.prepare(target: wanted) { line in Task { @MainActor in self.receive(line) } }
                preparedTargetID = wanted.id
                guard target == wanted else { return }
                withAnimation { bootArmed = true }       // boots as soon as DFU is seen (right away if it already is)
                append(device == .dfu ? "Built. Booting \(wanted.name)." : "Built. Waiting for DFU, then booting \(wanted.name).", .success)
            }
            return
        }
        guard device == .dfu || isMock else {
            withAnimation { bootArmed = true }
            append("Waiting for DFU, then booting \(target.name).", .info)
            return
        }
        withAnimation { bootStage = 0 }
        stopConsole()                                    // the phone is about to reboot; a new session starts after
        perform { [self] in
            defer { Task { @MainActor in try? await Task.sleep(nanoseconds: 4_000_000_000); withAnimation { self.bootStage = nil } } }
            beginAction("boot", title: "Starting the boot…")
            defer { endAction("boot") }
            let booted = target
            try await backend.boot(target: booted, verbose: verboseBoot) { line in Task { @MainActor in self.receive(line) } }
            withAnimation { bootStage = BootStage.all.count - 1 }
            // Test cards: run their test right after the boot (over SSH, RAM only).
            for call in booted.after {
                append("Running \(booted.kind)…", .info)
                try await backend.command(call.arguments, build: call.build, target: booted) { line in
                    Task { @MainActor in self.receive(line) }
                }
            }
            if !booted.after.isEmpty { append("\(booted.name): done.", .success) }
            startConsole()                               // live phone text from here on
        }
    }

    // MARK: live console

    var consoleRunning: Bool { consoleTask != nil }

    /// Starts streaming the phone's kernel log. It waits for SSH by itself, so it can start right after a boot.
    func startConsole() {
        guard consoleTask == nil else { return }
        consoleState = .waiting
        consoleLoss = nil
        consoleSource = .app
        appendConsole("Console started", .status)
        consoleTask = Task { [weak self] in
            guard let self else { return }
            do {
                try await self.backend.streamConsole(target: self.target) { record in
                    Task { @MainActor in self.receiveConsole(record) }
                }
            } catch {
                self.append("Console: \(error.localizedDescription)", .error)
            }
            self.consoleTask = nil
            self.consoleState = .off
        }
    }

    func stopConsole() {
        guard let task = consoleTask else { return }
        task.cancel()
        consoleTask = nil
        consoleState = .off
        appendConsole("Console stopped", .status)
    }

    /// `quiet`: replaying a saved session (no Log entries for old events).
    func receiveConsole(_ record: ConsoleRecord, date: Date = Date(), quiet: Bool = false) {
        switch record {
        case .line(let text):
            guard !text.trimmingCharacters(in: .whitespaces).isEmpty else { return }
            if consoleState != .live { consoleState = .live }
            appendConsole(text, .kernel, date)
        case .partial(let text):
            appendConsole(text, .partial, date)
        case .status(let state, let text):
            switch state {
            case "file": consoleFile = text; return
            case "waiting": consoleState = .waiting
            case "connected": consoleState = .live; consoleLoss = nil
            case "lost":
                let last = console.last(where: { $0.kind != .status })?.text ?? ""
                consoleLoss = ConsoleLoss(date: date, lastLine: last)
                consoleState = .waiting
                if !quiet { append("The phone stopped answering. Last console line: \(last)", .error) }
            case "stopped":
                if consoleTask == nil { consoleState = .off }
                return
            default: break
            }
            appendConsole(text, .status, date)
        }
    }

    private func appendConsole(_ text: String, _ kind: ConsoleLine.Kind, _ date: Date = Date()) {
        console.append(ConsoleLine(date: date, text: text, kind: kind))
        if console.count > Self.consoleLimit { console.removeFirst(console.count - Self.consoleLimit) }
    }

    /// Follows the newest saved console session (e.g. started from the terminal) while the app runs none itself.
    private func followConsoleFiles() {
        guard consoleTask == nil, let folder = backend.consoleFolder(target: target) else { return }
        let files = ((try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.lastPathComponent.hasPrefix("console-") && $0.pathExtension == "log" }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
        guard let newest = files.last else { return }
        if newest != followedURL {
            followedURL = newest; followedOffset = 0; followLeftover = Data()
            console.removeAll(); consoleLoss = nil; consoleState = .off
            consoleFile = newest.path; consoleSource = .file(newest)
            readFollowed(history: true)
        } else {
            readFollowed(history: false)
        }
    }

    private func readFollowed(history: Bool) {
        guard let url = followedURL, let handle = try? FileHandle(forReadingFrom: url) else { return }
        defer { try? handle.close() }
        let size = (try? handle.seekToEnd()) ?? 0
        if size < followedOffset { followedOffset = 0; followLeftover = Data() }     // file replaced
        var start = followedOffset
        if history && size > 400_000 { start = size - 400_000 }                     // long session: its last part
        guard size > start else { return }
        try? handle.seek(toOffset: start)
        let data = handle.readDataToEndOfFile()
        followedOffset = start + UInt64(data.count)
        followLeftover.append(data)
        var stamp = Date()
        while let newline = followLeftover.firstIndex(of: 0x0A) {
            let raw = String(decoding: followLeftover[followLeftover.startIndex..<newline], as: UTF8.self)
            followLeftover.removeSubrange(followLeftover.startIndex...newline)
            guard let (record, time) = ConsoleFileFormat.parse(raw) else { continue }
            if let time, let date = Self.today(at: time) { stamp = date }
            receiveConsole(record, date: history ? stamp : Date(), quiet: history)
        }
    }

    private static func today(at time: String) -> Date? {
        let parts = time.split(separator: ":").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        return Calendar.current.date(bySettingHour: parts[0], minute: parts[1], second: parts[2], of: Date())
    }

    func cancelArmedBoot() {
        withAnimation { bootArmed = false }
        append("Boot cancelled before it started.", .info)
    }

    /// One-off engine commands that aren't setup steps (maintenance on the installed system).
    /// Switch to a target and boot it (waits for DFU, then boots by itself).
    func bootTarget(id: String) {
        guard let wanted = PortTarget.all.first(where: { $0.id == id }) else { return }
        select(wanted)
        boot()
    }

    /// After a restore: forget this phone's setup progress (engine keeps a backup), then reload the step list.
    func resetPhoneSteps() {
        steps = InstallStep.pipeline
        runMaintenance("reset-phone-steps", title: "Start over")
    }

    /// Erase-restores the iPhone to stock iOS 15.8.8. `ipswPath` is a user-chosen local IPSW (nil means
    /// use a bundled 15.8.8 IPSW if present, otherwise download Apple's latest). Uses idevicerestore
    /// when it is installed; otherwise opens Finder and sets a non-error notice (never the
    /// "Something went wrong" alert).
    func restoreStock(ipswPath: String? = nil) {
        perform { [self] in
            notice = nil
            beginAction("restore-stock", title: "Restoring to stock iOS 15.8.8…")
            defer { endAction("restore-stock") }
            let result = try await backend.restoreStock(ipswPath: ipswPath) { line in
                Task { @MainActor in self.receive(line) }
            }
            switch result {
            case .completed:
                append("Restore to stock iOS 15.8.8 finished. Activate 15.8.8 to the Home Screen (no passcode) before starting Plusra1n.", .success)
            case .openedFinder(let revealed):
                if let revealed {
                    notice = "Finder was opened and your IPSW was revealed at \(revealed). Select your iPhone in the sidebar, Option-click Restore iPhone…, and choose that file. After the restore, activate iOS 15.8.8 to the Home Screen (no passcode) before starting Plusra1n. To restore from the app next time, install idevicerestore with brew install idevicerestore."
                } else {
                    notice = "Finder was opened — select your iPhone in the sidebar and click Restore iPhone…. After the restore, activate iOS 15.8.8 to the Home Screen (no passcode) before starting Plusra1n. To restore from the app next time, install idevicerestore with brew install idevicerestore."
                }
            }
        }
    }

    /// One engine command on its own build folder (the iOS 17 phone tools: diagnostics, logs, same-boot modem steps).
    /// Prompts become buttons as everywhere; read-only commands just run.
    func runEngine(_ arguments: [String], build: String = "20B82", title: String) {
        let id = arguments.joined(separator: " ")
        perform { [self] in
            append("\(title)…", .info)
            beginAction(id, title: "\(title)…")
            defer { endAction(id) }
            try await backend.command(arguments, build: build, target: target) { line in
                Task { @MainActor in self.receive(line) }
            }
            append("\(title): done.", .success)
        }
    }

    func runMaintenance(_ command: String, title: String) {
        perform { [self] in
            append("\(title)…", .info)
            beginAction(command, title: "\(title)…")
            defer { endAction(command) }
            try await backend.run(step: InstallStep(id: command, title: title, detail: "", needsPhone: true), target: target) { line in
                Task { @MainActor in self.receive(line) }
            }
            append("\(title): done.", .success)
            await refreshProgress()
        }
    }

    func runStep(_ step: InstallStep) {
        perform { [self] in try await execute(step) }
    }

    /// Runs one step and records its result on the list.
    /// Boots the ramdisk a step needs when it isn't running (waiting for DFU, with the DFU steps on screen).
    private func ensureRamdisk(for step: InstallStep) async throws {
        guard let kind = step.ramdisk, !isMock else { return }
        var status = await backend.ramdiskReadiness(target: target, expect: kind)
        for _ in 0..<30 where status.state == .busy {   // the background check can hold the port for up to ~50 s
            try await Task.sleep(nanoseconds: 2_000_000_000)
            status = await backend.ramdiskReadiness(target: target, expect: kind)
        }
        if status.ready { return }
        // Never reboot a ramdisk just because the check couldn't run: that sends the user to DFU for nothing.
        if status.state == .busy {
            throw BackendError(message: "Couldn't check the phone (the USB connection is in use). Try the step again in a moment.")
        }
        let name = kind == "stock" ? "stock" : target.version
        if status.state == .stuck {
            append("The ramdisk isn't responding properly; booting it again.", .warning)
        }
        guard let boot = steps.first(where: { $0.id == InstallStep.bootStepID(for: kind) }) else { return }
        append("\(step.title) needs the \(name) ramdisk, which isn't running. Booting it first.", .info)
        try await execute(boot)
        for _ in 0..<30 {                       // give SSH a moment to come up after the boot
            if await backend.ramdiskReadiness(target: target, expect: kind).ready { return }
            try await Task.sleep(nanoseconds: 2_000_000_000)
        }
        throw BackendError(message: "The \(name) ramdisk booted but isn't answering yet. Try the step again in a moment.")
    }

    private func waitForDFU(stepTitle: String) async throws {
        guard !isMock else { return }
        // Always re-check USB instead of trusting a cached `.dfu` state from an earlier step.
        let initial = await backend.deviceState()
        if initial != device { device = initial }
        if initial != .none && AppModel.key(initial) != AppModel.key(lastSeen) { lastSeen = initial }
        if device == .dfu { return }

        dfuWaitCancelled = false
        waitingForDFUStep = stepTitle
        append("Waiting for DFU before \(stepTitle) (\(dfuTiming.summary))…", .info)
        defer {
            waitingForDFUStep = nil
            dfuWaitCancelled = false
        }
        while device != .dfu {
            if dfuWaitCancelled { throw CancellationError() }
            try await Task.sleep(nanoseconds: 1_000_000_000)
            if dfuWaitCancelled { throw CancellationError() }
            let state = await backend.deviceState()
            if state != device { device = state }
            if state != .none && AppModel.key(state) != AppModel.key(lastSeen) { lastSeen = state }
        }
        append("DFU detected. Starting \(stepTitle).", .success)
    }

    func cancelDFUWait() {
        dfuWaitCancelled = true
    }

    private func execute(_ step: InstallStep) async throws {
        if step.id == "confirm" { attestationsAccepted = false }      // a new confirmation is asked, not reused
        if step.repeatable && step.needsPhone {
            try await waitForDFU(stepTitle: step.title)
        }
        try await ensureRamdisk(for: step)
        guard let index = steps.firstIndex(where: { $0.id == step.id }) else { return }
        steps[index].state = .running
        beginAction(step.id, title: "\(step.title)…")
        defer { endAction(step.id) }
        do {
            try await backend.run(step: step, target: target) { line in Task { @MainActor in self.receive(line) } }
            steps[index].state = steps[index].repeatable ? .pending : .done
            steps[index].lastRun = Date()
        } catch {
            // A declined confirmation or Stop leaves the step to do, not failed.
            steps[index].state = (promptCancelled || error is CancellationError) ? .pending : .failed(error.localizedDescription)
            throw error
        }
    }

    @Published var waitingForDFUStep: String?   // set while waiting for DFU before a phone boot
    private var dfuWaitCancelled = false

    /// One press for the whole setup: runs every remaining step in order. Before a step that boots the phone it
    /// waits for DFU (the DFU steps show on screen) and carries on by itself. Stops on the first error or a
    /// cancelled confirmation; steps that write to the phone still ask with a button.
    func continueSetup() {
        perform { [self] in
            while let next = nextStep {
                try await execute(next)
            }
            append("Setup finished. Boot from the Boot screen.", .success)
        }
    }

    /// The first step still to do: not done, and (for boots) never run.
    var nextStep: InstallStep? {
        steps.first { $0.repeatable ? $0.lastRun == nil : $0.state != .done }
    }

    /// Runs the next step only. Device-writing steps always need a click.
    func runNext() {
        if let next = nextStep { runStep(next) }
    }

    func setChoice(_ extra: Extra, _ choice: String) {
        guard let index = extras.firstIndex(where: { $0.id == extra.id }) else { return }
        extras[index].choice = choice
    }

    func toggle(_ extra: Extra) {
        guard let index = extras.firstIndex(where: { $0.id == extra.id }) else { return }
        let enable = !extras[index].enabled
        perform { [self] in
            beginAction("extra:\(extra.id)", title: "\(enable ? "Installing" : "Removing") \(extra.title)…")
            defer { endAction("extra:\(extra.id)") }
            try await backend.setExtra(extras[index], enabled: enable, target: target) { line in
                Task { @MainActor in self.receive(line) }
            }
            extras[index].enabled = enable
        }
    }

    func runSurvey() {
        perform { [self] in
            append("./run.sh --target \(target.id) survey", .info)
            beginAction("survey", title: "Reading the kernel…")
            defer { endAction("survey") }
            survey = try await backend.survey(target: target)
            append("Survey finished.", .success)
        }
    }

    func demoCycleDevice() {
        (backend as? MockBackend)?.cycleDeviceForDemo()
        Task { await refreshDevice() }
    }
}
