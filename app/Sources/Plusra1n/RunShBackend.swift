import Foundation
import CryptoKit
import Darwin
import AppKit

/// A question the engine asks on its terminal. Typed confirmations must be typed by the user in the app's sheet;
/// the backend never answers them itself.
struct EnginePrompt: Identifiable, Equatable {
    enum Kind: Equatable { case phrase(String), yesNo }
    let id = UUID()
    let kind: Kind
    let question: String      // the prompt line
    let context: [String]     // the engine's lines just before it (what the action does)
}

/// Finds the Plusra1n engine: $PLUSRA1N_ROOT, then parent folders above the app bundle, then ~/Plusra1n.
/// If none exists and the app bundles engine.tar.gz in Contents/Resources, unpacks it into ~/Plusra1n.
enum EngineLocator {
    static func root() -> URL? {
        let fm = FileManager.default
        func ok(_ url: URL) -> Bool { fm.isExecutableFile(atPath: url.appendingPathComponent("run.sh").path) }
        if let env = ProcessInfo.processInfo.environment["PLUSRA1N_ROOT"] {
            let url = URL(fileURLWithPath: env)
            if ok(url) { return url }
        }
        var url = Bundle.main.bundleURL
        for _ in 0..<6 {
            url = url.deletingLastPathComponent()
            if ok(url) { return url }
        }
        let home = fm.homeDirectoryForCurrentUser.appendingPathComponent("Plusra1n")
        if let archive = Bundle.main.resourceURL?.appendingPathComponent("engine.tar.gz"),
           fm.fileExists(atPath: archive.path) {
            let isGitCheckout = fm.fileExists(atPath: home.appendingPathComponent(".git").path)
            let bundledHash = (Bundle.main.resourceURL?.appendingPathComponent("engine.tar.gz.sha256"))
                .flatMap { try? String(contentsOf: $0, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines) }
            let stampURL = home.appendingPathComponent(".engine-sha256")
            let installedHash = try? String(contentsOf: stampURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
            let needsUnpack = !ok(home) || (!isGitCheckout && bundledHash != nil && installedHash != bundledHash)
            if needsUnpack {
                if unpack(archive: archive, to: home, fm: fm) {
                    if let bundledHash { try? bundledHash.write(to: stampURL, atomically: true, encoding: .utf8) }
                }
            }
        }
        return ok(home) ? home : nil
    }

    private static func unpack(archive: URL, to dest: URL, fm: FileManager) -> Bool {
        do {
            try fm.createDirectory(at: dest, withIntermediateDirectories: true)
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/tar")
            proc.arguments = ["-xzf", archive.path, "-C", dest.path]
            try proc.run()
            proc.waitUntilExit()
            return proc.terminationStatus == 0
        } catch {
            return false
        }
    }
}

/// The real engine: runs `./run.sh --target <t> …` in a pseudo-terminal (the engine requires a TTY for typed
/// confirmations), streams its lines into the log with their tones, and routes every prompt to `prompter`.
final class RunShBackend: Plusra1nBackend {
    let root: URL
    /// Set by AppModel: shows the prompt to the user and returns what they typed (nil = cancel).
    var prompter: (@MainActor (EnginePrompt) async -> String?)?
    /// The phone's board (N66AP Samsung / N66MAP TSMC) as last seen over USB, kept across launches. Read from several
    /// tasks at once (the 1 s poll, readiness checks, engine runs), so it sits behind a lock.
    private let boardLock = NSLock()
    private var seenBoard: String? = UserDefaults.standard.string(forKey: "phoneBoard")
    /// nil until a phone has been seen once (on this Mac, ever).
    var knownBoard: String? { boardLock.withLock { seenBoard } }
    var detectedBoard: String? { knownBoard }
    /// For reading recorded progress before any phone was seen: the Samsung board's folders.
    var board: String { knownBoard ?? "N66AP" }

    private func noteBoard(_ value: String) {
        let upper = value.uppercased()
        guard upper.hasPrefix("N66") else { return }
        boardLock.withLock {
            guard seenBoard != upper else { return }
            seenBoard = upper
            UserDefaults.standard.set(upper, forKey: "phoneBoard")
        }
    }

    /// libimobiledevice's ideviceinfo (normal-iOS detection): Homebrew on Apple Silicon or Intel, or PATH.
    private let ideviceinfo: String? = {
        let path = (ProcessInfo.processInfo.environment["PATH"] ?? "").split(separator: ":").map(String.init)
        return (["/opt/homebrew/bin", "/usr/local/bin"] + path)
            .map { "\($0)/ideviceinfo" }
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }()

    init(root: URL) { self.root = root }

    // MARK: device

    func deviceState() async -> DeviceState {
        if let rec = try? await capture(root.appendingPathComponent("Darwin/irecovery").path, ["-q"], timeout: 4) {
            let mode = rec.firstMatch(#"MODE: (\w+)"#)
            if let model = rec.firstMatch(#"MODEL: (\w+)"#) { noteBoard(model) }
            if mode == "DFU" { return .dfu }
            if mode == "Recovery" { return .recovery }
        }
        guard let info = ideviceinfo else { return .none }
        if let type = try? await capture(info, ["-s", "-k", "ProductType"], timeout: 4).trimmed, type.hasPrefix("iPhone") {
            let version = (try? await capture(info, ["-s", "-k", "ProductVersion"], timeout: 4).trimmed) ?? "?"
            if let hw = try? await capture(info, ["-s", "-k", "HardwareModel"], timeout: 4).trimmed, !hw.isEmpty { noteBoard(hw) }
            return .normal(name: type == "iPhone8,2" ? "iPhone 6s Plus" : type, version: "iOS \(version)")
        }
        return .none
    }

    /// Phone in normal iOS: is a passcode set? nil when it can't be read (no libimobiledevice, not paired, other mode).
    func passcodeSet() async -> Bool? {
        guard let info = ideviceinfo,
              let answer = try? await capture(info, ["-k", "PasswordProtected"], timeout: 4).trimmed else { return nil }
        return answer == "true" ? true : (answer == "false" ? false : nil)
    }

    // MARK: actions

    func boot(target: PortTarget, verbose: Bool, log: @escaping (LogLine) -> Void) async throws {
        var command = target.bootCommand
        // A kernel borrowed from another build comes from this phone's own board folder (n66ap- or n66map-).
        if let index = command.firstIndex(of: "--kernel-from"), index + 1 < command.count,
           let build = command[index + 1].split(separator: "-").last {
            command[index + 1] = "\(board.lowercased())-\(build)"
        }
        // Only the full-system iBEC carries system_boot_args; ramdisk boots keep their own -v.
        if command.contains("ios16") && !command.contains("ios16-sshrd") {
            command.append(verbose ? "--verbose" : "--no-verbose")
        }
        try await engine(target, command, log: log)
    }

    func command(_ arguments: [String], build: String, target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        try await engine(target, arguments, build: build, log: log)
    }

    /// Mac-side builds a boot needs first (e.g. an iOS 17 test kernel, then its bundle). Never touches the phone.
    func prepare(target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        // The iOS 17 tests are profiled (iBEC, PCIe, GPU, display) for the Samsung A9 board only so far.
        if target.prepare.contains(where: { $0.build == "21H461" }) && board.uppercased() != "N66AP" {
            throw BackendError(message: "The iOS 17 tests are only built for the Samsung A9 iPhone 6s Plus (N66AP) so far; this phone is \(board).")
        }
        for call in target.prepare {
            let arguments = call.arguments.map { $0.replacingOccurrences(of: "{board}", with: board.lowercased()) }
            try await engine(target, arguments, build: call.build, log: log)
        }
    }

    func run(step: InstallStep, target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        try await engine(target, step.id.split(separator: " ").map(String.init), log: log)
    }

    func restoreStock(ipswPath: String?, log: @escaping (LogLine) -> Void) async throws -> RestoreStockResult {
        let ipsw = try resolveStockIPSW(ipswPath)
        guard let tool = Self.findIdeviceRestore(root: root) else {
            return openFinderForRestore(ipsw: ipsw, log: log)
        }
        // -y skips idevicerestore's own confirmation: the app already asked with a destructive dialog.
        let arguments: [String]
        if let ipsw {
            arguments = ["-y", "-e", ipsw.path]
            log(LogLine(text: "\(tool) -y -e \(ipsw.lastPathComponent)", tone: .info))
        } else {
            arguments = ["-y", "-e", "-l"]
            log(LogLine(text: "\(tool) -y -e -l  (no local 15.8.8 IPSW; fetching the latest signed IPSW from Apple)", tone: .info))
        }
        try await runIdeviceRestore(tool: tool, arguments: arguments, log: log)
        return .completed
    }

    /// A user-chosen IPSW if that path exists; otherwise the bundled 15.8.8 IPSW under the engine root;
    /// otherwise nil (idevicerestore should fetch Apple's latest with `-l`). A chosen path that is
    /// missing is an error rather than a silent download.
    private func resolveStockIPSW(_ ipswPath: String?) throws -> URL? {
        let fm = FileManager.default
        if let ipswPath, !ipswPath.isEmpty {
            guard fm.fileExists(atPath: ipswPath) else {
                throw BackendError(message: "The selected IPSW isn't there: \(ipswPath)")
            }
            return URL(fileURLWithPath: ipswPath)
        }
        let bundled = root.appendingPathComponent("inputs/ipsw/iPhone_5.5_15.8.8_19H422_Restore.ipsw")
        if fm.fileExists(atPath: bundled.path) { return bundled }
        return nil
    }

    func setExtra(_ extra: Extra, enabled: Bool, target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        switch (extra.id, enabled) {
        case ("assistive-touch", true): try await engine(target, ["assistive-touch"], log: log)
        case ("trollstore", true):
            try await engine(target, ["install", "trollstore", "--host-app", extra.choice ?? "Tips"], log: log)
        case ("hactivate", true):
            try await engine(target, ["install17", "activation-hactivate"], build: "21H461", log: log)
            log(LogLine(text: "Now rebuild the iOS 17 boot (Full system \u{2192} prepare) and reboot iOS 17.", tone: .info))
        case ("hactivate", false):
            try await engine(target, ["install17", "activation-hactivate-restore"], build: "21H461", log: log)
            log(LogLine(text: "Now rebuild the iOS 17 boot (Full system \u{2192} prepare) and reboot iOS 17.", tone: .info))
        case ("ssh", _): throw BackendError(message: "Full-system SSH is chosen during Install (the installer asks).")
        default: throw BackendError(message: "\(extra.title) can't be \(enabled ? "installed" : "removed") from the app yet.")
        }
    }

    func survey(target: PortTarget) async throws -> [SurveyRow] {
        let url = root.appendingPathComponent("work/targets/\(target.engineTarget(board: board))/survey.json")
        guard let data = try? Data(contentsOf: url),
              let json = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let rows = json["transplants"] as? [[String: Any]] else {
            throw BackendError(message: "No survey yet for \(target.engineTarget(board: board)). Run Survey.")
        }
        return rows.map { row in
            let verdict = (row["verdict"] as? String ?? "").uppercased()
            let kind: SurveyRow.Verdict = verdict.hasPrefix("PORTABLE") ? .portable : verdict.hasPrefix("NATIVE") ? .native
                : verdict.contains("NEW SLOT") ? .newSlot : verdict.hasPrefix("BLOCK") ? .blocked : .unknown
            func short(_ key: String) -> String? {
                guard let name = row[key] as? String else { return nil }
                for prefix in ["com.apple.driver.", "com.apple.iokit.", "com.apple."] where name.hasPrefix(prefix) {
                    return String(name.dropFirst(prefix.count))
                }
                return name
            }
            return SurveyRow(stage: row["stage"] as? String ?? "?", driver: short("donor") ?? "?",
                             slot: short("slot") ?? "personality swap", verdict: kind)
        }
    }

    func kernelProgress(target: PortTarget) async -> (ported: Int, total: Int, held: Int) {
        let url = root.appendingPathComponent("profiles/targets/\(target.engineTarget(board: board))/kernel-stages.json")
        guard let data = try? Data(contentsOf: url),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let stages = json["stages"] as? [[String: Any]] else { return (0, 0, 0) }
        let ported = stages.filter { ($0["ported"] as? Bool) ?? ($0["base"] != nil) }.count
        // "Held" = deliberately not ported yet (e.g. NB7, kept in reserve): optional, not missing.
        let held = stages.filter { ($0["ported"] as? Bool) == false && (($0["purpose"] as? String) ?? "").lowercased().contains("held") }.count
        return (ported, stages.count, held)
    }

    private func state(_ target: PortTarget) -> [String: [String: Any]] {
        rawState(engineTarget: target.engineTarget(board: board))
    }

    private func rawState(engineTarget: String) -> [String: [String: Any]] {
        let url = root.appendingPathComponent("work/targets/\(engineTarget)/state.json")
        guard let data = try? Data(contentsOf: url),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
        return json["stages"] as? [String: [String: Any]] ?? [:]
    }

    func completedStages(target: PortTarget) async -> [String: Date] {
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let stages = state(target)
        var out: [String: Date] = [:]
        for (name, record) in stages {
            // The engine accepts confirmations for 24 h (confirm.py require_confirmed): show it pending once expired,
            // so Continue setup asks again instead of failing later with "Confirmations expired".
            if name == "confirmation", let time = record["unix_time"] as? Double,
               Date().timeIntervalSince1970 - time > 24 * 3600 { continue }
            if let at = record["at"] as? String { out[name] = iso.date(from: at) ?? Date.distantPast }
        }
        // After an app update that changes rootfs-reference.json, staged or installed
        // patches can be stale. Mark Install as not done so Continue setup rebuilds them.
        if !rootfsPatchesCurrent(target: target, stages: stages) {
            out.removeValue(forKey: "install-preboot")
        }
        return out
    }

    /// Staged install-patches (and any already-installed archive) must match the current rootfs-reference.json.
    private func rootfsPatchesCurrent(target: PortTarget, stages: [String: [String: Any]]) -> Bool {
        let work = root.appendingPathComponent("work/targets/\(target.engineTarget(board: board))")
        let reference = root.appendingPathComponent("profiles/targets/\(target.engineTarget(board: board))/rootfs-reference.json")
        guard FileManager.default.fileExists(atPath: reference.path),
              let lock = sha256Hex(reference) else { return true }
        let patchesURL = work.appendingPathComponent("install-patches/patches.json")
        guard let data = try? Data(contentsOf: patchesURL),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let staged = json["source_lock_sha256"] as? String,
              staged == lock else { return false }
        guard let installed = stages["install-patches"] else { return true }
        if let installedLock = installed["source_lock_sha256"] as? String {
            return installedLock == lock
        }
        // Legacy receipts from before source_lock_sha256 was recorded: the archive hash must still match.
        guard let archive = installed["archive_sha256"] as? String,
              let variants = json["variants"] as? [String: Any] else { return false }
        let name = (installed["ssh"] as? Bool) == false ? "without-ssh" : "with-ssh"
        guard let variant = variants[name] as? [String: Any],
              let expected = variant["sha256"] as? String else { return false }
        return archive == expected
    }

    private func sha256Hex(_ url: URL) -> String? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    func ramdiskReadiness(target: PortTarget, expect: String) async -> RamdiskReadiness {
        let args = ["--target", target.engineTarget(board: board), "ramdisk-status", "--expect", expect]
        guard let output = try? await capture(root.appendingPathComponent("run.sh").path, args, timeout: 60),
              let line = output.split(separator: "\n").last(where: { $0.hasPrefix("{") }),
              let json = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else {
            return RamdiskReadiness(state: .unknown, detail: "Couldn't check the phone.")
        }
        return RamdiskReadiness(state: RamdiskReadiness.State(rawValue: json["state"] as? String ?? "") ?? .unknown,
                                detail: json["detail"] as? String ?? "")
    }

    func appRepair(target: PortTarget) async -> AppRepairStatus {
        let stages = state(target)
        let staged = stages["install-staged-apps"] != nil
        guard let record = stages["install-replaced-apps"] else { return AppRepairStatus(stagedAtInstall: staged) }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let at = (record["at"] as? String).flatMap { iso.date(from: $0) } ?? Date.distantPast
        return AppRepairStatus(replaced: record["apps"] as? [String] ?? [], at: at, stagedAtInstall: staged)
    }

    func installedExtras(target: PortTarget) async -> Set<String> {
        let stages = state(target)
        var out = Set<String>()
        if (stages["install-patches"]?["ssh"] as? Bool) == true { out.insert("ssh") }
        if stages["install-trollstore"] != nil { out.insert("trollstore") }
        // The hactivation patch records under the 21H461 engine target (install17), not the selected port's state.
        let hac = rawState(engineTarget: "\(board.lowercased())-21H461")["system-patch-mobileactivationd-hactivate"]
        if (hac?["state"] as? String) == "installed" { out.insert("hactivate") }
        return out
    }

    func problems() async -> [String] {
        let fm = FileManager.default
        var out: [String] = []
        // Only tools shipped inside the app are checked: img4 and iBoot64Patcher are downloaded (pinned, verified)
        // by the engine on first use, and libimobiledevice is optional (it only spots a phone booted into iOS).
        for tool in ["Darwin/irecovery", "Darwin/gaster", "Darwin/iproxy", "Darwin/sshpass"]
            where !fm.isExecutableFile(atPath: root.appendingPathComponent(tool).path) {
            out.append("Part of Plusra1n is missing (\((tool as NSString).lastPathComponent)). Download and reinstall the app.")
        }
        #if arch(arm64)
        // Several bundled tools are Intel builds: Apple Silicon runs them through Rosetta, which a new Mac lacks.
        if !fm.fileExists(atPath: "/Library/Apple/usr/share/rosetta/rosetta") {
            out.append(AppModel.rosettaProblem)
        }
        #endif
        // Any iOS version this board supports counts: 16.1 or 16.7.16 (each builds into its own target folder).
        let builds = Set(PortTarget.all.map(\.engineBuild))
        let built = builds.contains { build in
            let output = root.appendingPathComponent("output/targets/\(board.lowercased())-\(build)")
            return ["ios16-sshrd", "ios16"].allSatisfy { fm.fileExists(atPath: output.appendingPathComponent("\($0)/receipt.json").path) }
        }
        if !built {
            out.append("The boot files aren't built yet (Install screen).")
        }
        return out
    }

    // MARK: live console

    func consoleFolder(target: PortTarget) -> URL? {
        root.appendingPathComponent("work/targets/\(target.engineTarget(board: board))/diagnostics")
    }

    /// Port for the console's own USB forward, separate from the boot/install forward (2222) so they never clash.
    static let consolePort = 2223

    func streamConsole(target: PortTarget, record: @escaping (ConsoleRecord) -> Void) async throws {
        let process = Process()
        process.executableURL = root.appendingPathComponent("run.sh")
        process.arguments = ["--target", target.engineTarget(board: board), "console", "--format", "app",
                             "--port", String(Self.consolePort)]
        process.currentDirectoryURL = root
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        process.standardInput = FileHandle.nullDevice
        let splitter = LineSplitter()
        pipe.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            guard !data.isEmpty else { return }
            for raw in splitter.feed(data) {
                if let parsed = ConsoleRecord.parse(raw) { record(parsed) }
            }
        }
        defer { pipe.fileHandleForReading.readabilityHandler = nil }
        try await withTaskCancellationHandler {
            let _: Int32 = try await withCheckedThrowingContinuation { continuation in
                process.terminationHandler = { continuation.resume(returning: $0.terminationStatus) }
                do {
                    try process.run()
                    if Task.isCancelled { process.terminate() }   // cancelled while starting
                } catch { continuation.resume(throwing: error) }
            }
        } onCancel: {
            if process.isRunning { process.terminate() }        // SIGTERM: the engine closes its forward and file
        }
    }

    // MARK: engine process in a pseudo-terminal

    /// `build` runs the engine on another build folder of the same board (e.g. 21H461 for an iOS 17 kernel).
    func engine(_ target: PortTarget, _ arguments: [String], build: String? = nil,
                log: @escaping (LogLine) -> Void) async throws {
        let engineTarget = build.map { "\(board.lowercased())-\($0)" } ?? target.engineTarget(board: board)
        // The two 6s Plus boards build different files: never guess before the phone has been seen once.
        guard knownBoard != nil else {
            throw BackendError(message: "Plug in your iPhone 6s Plus once (any mode: normal, Recovery or DFU) so Plusra1n can tell which chip it has. Then try again.")
        }
        // Not every iOS version has a profile for both 6s Plus boards.
        let profile = root.appendingPathComponent("profiles/targets/\(engineTarget)")
        guard FileManager.default.fileExists(atPath: profile.path) else {
            throw BackendError(message: "\(target.version) isn't available for this iPhone 6s Plus board (\(board)) yet. Pick another iOS version.")
        }
        let args = ["--target", engineTarget] + arguments
        log(LogLine(text: "./run.sh " + args.joined(separator: " "), tone: .info))
        var master: Int32 = -1, slave: Int32 = -1
        guard openpty(&master, &slave, nil, nil, nil) == 0 else { throw BackendError(message: "Could not open a terminal for the engine.") }
        let process = Process()
        process.executableURL = root.appendingPathComponent("run.sh")
        process.arguments = args
        process.currentDirectoryURL = root
        let tty = FileHandle(fileDescriptor: slave, closeOnDealloc: true)
        process.standardInput = tty; process.standardOutput = tty; process.standardError = tty
        let output = FileHandle(fileDescriptor: master, closeOnDealloc: true)
        let reader = PromptReader(log: log, prompter: prompter) { answer in
            try? output.write(contentsOf: Data((answer + "\n").utf8))   // the engine may have exited already
        }
        output.readabilityHandler = { handle in
            let data = handle.availableData
            if !data.isEmpty { reader.feed(data) }
        }
        // Plusra1n.app can't answer a password prompt: tell the engine so it stops with a message instead.
        process.environment = ProcessInfo.processInfo.environment.merging(["PLUSRA1N_APP": "1"]) { $1 }
        let status: Int32 = try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                process.terminationHandler = { continuation.resume(returning: $0.terminationStatus) }
                do { try process.run() } catch { continuation.resume(throwing: error) }
            }
        } onCancel: {
            if process.isRunning { process.interrupt() }   // Ctrl-C: the engine unwinds and closes its forward
        }
        try? tty.close()
        usleep(200_000)                                  // let the last output drain
        output.readabilityHandler = nil
        reader.flush()
        if Task.isCancelled { throw CancellationError() }
        guard status == 0 else {
            throw BackendError(message: reader.lastError ?? "The engine stopped (exit \(status)). See the Log.")
        }
    }

    /// Looks for idevicerestore in the usual Homebrew paths, a user install under
    /// ~/Developer/idevicerestore-src/install/bin, the engine's Darwin folder, then PATH.
    /// Never hardcodes a username: the Developer path is resolved from the current home directory.
    private static func findIdeviceRestore(root: URL) -> String? {
        let fm = FileManager.default
        let homeTool = fm.homeDirectoryForCurrentUser
            .appendingPathComponent("Developer/idevicerestore-src/install/bin/idevicerestore").path
        var candidates = [
            "/opt/homebrew/bin/idevicerestore",
            "/usr/local/bin/idevicerestore",
            homeTool,
            root.appendingPathComponent("Darwin/idevicerestore").path,
        ]
        let pathEnv = ProcessInfo.processInfo.environment["PATH"] ?? ""
        for dir in pathEnv.split(separator: ":") {
            candidates.append("\(dir)/idevicerestore")
        }
        var seen = Set<String>()
        for candidate in candidates {
            if !seen.insert(candidate).inserted { continue }
            if fm.isExecutableFile(atPath: candidate) { return candidate }
        }
        return nil
    }

    /// Opens Finder so the user can Restore iPhone… from the sidebar. This is a successful fallback, not an error.
    /// When a local IPSW was chosen, that file is revealed and the log tells the user to Option-click Restore iPhone….
    private func openFinderForRestore(ipsw: URL?, log: @escaping (LogLine) -> Void) -> RestoreStockResult {
        if let ipsw, FileManager.default.fileExists(atPath: ipsw.path) {
            NSWorkspace.shared.activateFileViewerSelecting([ipsw])
            log(LogLine(text: "idevicerestore isn't installed. Your IPSW was revealed in Finder at \(ipsw.path). Select your iPhone in the sidebar, Option-click Restore iPhone…, and choose that file. After the restore, activate iOS 15.8.8 to the Home Screen (no passcode) before starting Plusra1n. To restore from the app next time, install idevicerestore with brew install idevicerestore.", tone: .info))
            return .openedFinder(ipswPath: ipsw.path)
        }
        let opened = openFinder()
        if opened {
            log(LogLine(text: "idevicerestore isn't installed. Finder was opened — select your iPhone in the sidebar and click Restore iPhone…. After the restore, activate iOS 15.8.8 to the Home Screen (no passcode) before starting Plusra1n. To restore from the app next time, install idevicerestore with brew install idevicerestore.", tone: .info))
        } else {
            log(LogLine(text: "idevicerestore isn't installed. Open Finder, select your iPhone in the sidebar, and click Restore iPhone…. After the restore, activate iOS 15.8.8 to the Home Screen (no passcode) before starting Plusra1n. To restore from the app next time, install idevicerestore with brew install idevicerestore.", tone: .info))
        }
        return .openedFinder(ipswPath: nil)
    }

    private func openFinder() -> Bool {
        let finder = URL(fileURLWithPath: "/System/Library/CoreServices/Finder.app")
        if FileManager.default.fileExists(atPath: finder.path) {
            NSWorkspace.shared.openApplication(at: finder, configuration: NSWorkspace.OpenConfiguration())
            return true
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        process.arguments = ["-a", "Finder"]
        do {
            try process.run()
            process.waitUntilExit()
            return process.terminationStatus == 0
        } catch {
            return false
        }
    }

    private func runIdeviceRestore(tool: String, arguments: [String], log: @escaping (LogLine) -> Void) async throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = arguments
        process.currentDirectoryURL = root
        var env = ProcessInfo.processInfo.environment
        let extras = ["/opt/homebrew/bin", "/usr/local/bin"]
        let existing = env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"
        env["PATH"] = (extras + [existing]).joined(separator: ":")
        // A prefix install (e.g. ~/Developer/idevicerestore-src/install/bin) may keep dylibs in ../lib.
        // GUI apps don't inherit a shell's DYLD_LIBRARY_PATH, so set it from the binary's own prefix.
        let libDir = URL(fileURLWithPath: tool).deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("lib")
        if FileManager.default.fileExists(atPath: libDir.path) {
            let existingDyld = env["DYLD_LIBRARY_PATH"] ?? ""
            env["DYLD_LIBRARY_PATH"] = ([libDir.path, existingDyld]).filter { !$0.isEmpty }.joined(separator: ":")
        }
        process.environment = env
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        process.standardInput = FileHandle.nullDevice
        let sink = RestoreSink(log: log)
        pipe.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            guard !data.isEmpty else { return }
            sink.feed(data)
        }
        defer { pipe.fileHandleForReading.readabilityHandler = nil }
        let status: Int32 = try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                process.terminationHandler = { continuation.resume(returning: $0.terminationStatus) }
                do { try process.run() } catch { continuation.resume(throwing: error) }
            }
        } onCancel: {
            if process.isRunning { process.interrupt() }
        }
        usleep(200_000)
        sink.finish()
        if Task.isCancelled {
            log(LogLine(text: "Restore stopped. If the phone shows a cable or Recovery screen, run Restore again to finish.", tone: .warning))
            throw CancellationError()
        }
        guard status == 0 else {
            throw BackendError(message: sink.lastError ?? "idevicerestore stopped (exit \(status)). See the Log.")
        }
    }

    private func capture(_ tool: String, _ arguments: [String], timeout: TimeInterval) async throws -> String {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = arguments
        let pipe = Pipe()
        process.standardOutput = pipe; process.standardError = FileHandle.nullDevice
        // Collect output as it arrives instead of reading to EOF afterwards: a child that inherited the pipe
        // (an iproxy or ssh) would otherwise keep it open and block this read forever.
        let collected = LockedData()
        pipe.fileHandleForReading.readabilityHandler = { collected.append($0.availableData) }
        defer { pipe.fileHandleForReading.readabilityHandler = nil }
        try process.run()
        let deadline = Date().addingTimeInterval(timeout)
        while process.isRunning && Date() < deadline { try await Task.sleep(nanoseconds: 50_000_000) }
        if process.isRunning { process.terminate() }
        try await Task.sleep(nanoseconds: 100_000_000)      // the last chunk
        return String(decoding: collected.value, as: UTF8.self)
    }
}

/// A byte buffer filled from a pipe callback and read once the process is done.
final class LockedData: @unchecked Sendable {
    private var data = Data()
    private let lock = NSLock()
    func append(_ chunk: Data) { lock.withLock { data.append(chunk) } }
    var value: Data { lock.withLock { data } }
}

/// Collects pipe output and hands back complete lines (newline and carriage return removed).
final class LineSplitter: @unchecked Sendable {
    private var buffer = Data()
    private let lock = NSLock()

    func feed(_ data: Data) -> [String] {
        lock.lock(); defer { lock.unlock() }
        buffer.append(data)
        var lines: [String] = []
        while let newline = buffer.firstIndex(of: 0x0A) {
            lines.append(String(decoding: buffer[buffer.startIndex..<newline], as: UTF8.self)
                .replacingOccurrences(of: "\r", with: ""))
            buffer.removeSubrange(buffer.startIndex...newline)
        }
        return lines
    }
}

/// Splits the engine's terminal output into lines with tones, and spots prompts waiting for input.
final class PromptReader {
    private var buffer = ""
    private var recent: [String] = []
    private var asking = false
    private let lock = NSLock()
    private let log: (LogLine) -> Void
    private let prompter: (@MainActor (EnginePrompt) async -> String?)?
    private let answer: (String) -> Void
    private(set) var lastError: String?

    init(log: @escaping (LogLine) -> Void, prompter: (@MainActor (EnginePrompt) async -> String?)?, answer: @escaping (String) -> Void) {
        self.log = log; self.prompter = prompter; self.answer = answer
    }

    func feed(_ data: Data) {
        lock.lock(); defer { lock.unlock() }
        buffer += String(decoding: data, as: UTF8.self)
        while let index = buffer.firstIndex(where: { $0.isNewline }) {   // a pty sends "\r\n", one Character in Swift
            emit(String(buffer[..<index]))
            buffer.removeSubrange(...index)
        }
        checkPrompt()
    }

    func flush() {
        lock.lock(); defer { lock.unlock() }
        if !buffer.isEmpty { emit(buffer); buffer = "" }
    }

    private func emit(_ raw: String) {
        let (text, tone) = Self.parse(raw)
        guard !text.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        if text.hasPrefix("Running:") { log(LogLine(text: text, tone: .trace)); return }
        recent = Array((recent + [text]).suffix(8))
        if tone == .error { lastError = text.replacingOccurrences(of: "ERROR: ", with: "") }
        log(LogLine(text: text, tone: tone))
    }

    private func checkPrompt() {
        guard !asking else { return }
        let (line, _) = Self.parse(buffer)
        let kind: EnginePrompt.Kind
        if let phrase = line.firstMatch(#"Type (?:exactly )?'([^']+)' to (?:proceed|continue): ?$"#) {
            kind = .phrase(phrase)
        } else if line.range(of: #"\[Y/n\]: ?$"#, options: .regularExpression) != nil {
            kind = .yesNo
        } else { return }
        asking = true
        let prompt = EnginePrompt(kind: kind, question: line, context: recent)
        log(LogLine(text: line, tone: .warning))
        buffer = ""
        Task { @MainActor [prompter, answer] in
            let reply = await prompter?(prompt) ?? nil
            answer(reply ?? "")                          // nothing typed = the engine cancels the action
            self.finishAsking()
        }
    }

    private func finishAsking() {
        lock.withLock { asking = false }
    }

    /// Strips ANSI colours and maps the engine's say() tones (36 info, 32 success, 33 warning, 31 error).
    static func parse(_ raw: String) -> (String, LogLine.Tone) {
        var tone = LogLine.Tone.info
        if raw.contains("\u{1b}[32m") { tone = .success } else if raw.contains("\u{1b}[33m") { tone = .warning }
        else if raw.contains("\u{1b}[31m") { tone = .error }
        let text = raw.replacingOccurrences(of: "\u{1b}\\[[0-9;]*m", with: "", options: .regularExpression)
        if text.hasPrefix("ERROR:") { tone = .error }
        return (text, tone)
    }
}

/// Splits restore tool output on both newlines and carriage returns so percentage ticks update live.
final class RestoreLineSplitter: @unchecked Sendable {
    private var buffer = Data()
    private let lock = NSLock()

    func feed(_ data: Data) -> [String] {
        lock.lock(); defer { lock.unlock() }
        buffer.append(data)
        var lines: [String] = []
        while let index = buffer.firstIndex(where: { $0 == 0x0A || $0 == 0x0D }) {
            let line = String(decoding: buffer[buffer.startIndex..<index], as: UTF8.self)
            var next = buffer.index(after: index)
            if buffer[index] == 0x0D && next < buffer.endIndex && buffer[next] == 0x0A {
                next = buffer.index(after: next)
            }
            buffer.removeSubrange(..<next)
            if !line.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { lines.append(line) }
        }
        return lines
    }

    func flush() -> String? {
        lock.lock(); defer { lock.unlock() }
        guard !buffer.isEmpty else { return nil }
        let line = String(decoding: buffer, as: UTF8.self)
        buffer.removeAll()
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : line
    }
}

/// Streams idevicerestore lines into the log and remembers the last error line for a failed exit.
final class RestoreSink: @unchecked Sendable {
    private let lock = NSLock()
    private let log: (LogLine) -> Void
    private let splitter = RestoreLineSplitter()
    private(set) var lastError: String?

    init(log: @escaping (LogLine) -> Void) { self.log = log }

    func feed(_ data: Data) {
        for raw in splitter.feed(data) { emit(raw) }
    }

    func finish() {
        if let leftover = splitter.flush() { emit(leftover) }
    }

    private func emit(_ raw: String) {
        let text = raw.replacingOccurrences(of: "\u{1b}\\[[0-9;]*[A-Za-z]", with: "", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        let lower = text.lowercased()
        let tone: LogLine.Tone
        if lower.hasPrefix("error") || lower.contains("error:") || lower.contains(" failed") || lower.hasPrefix("failed") {
            tone = .error
            lock.lock(); lastError = text; lock.unlock()
        } else if lower.contains("successful") || lower.hasPrefix("done") {
            tone = .success
        } else {
            tone = .info
        }
        log(LogLine(text: text, tone: tone))
    }
}

private extension String {
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
    func firstMatch(_ pattern: String) -> String? {
        guard let re = try? NSRegularExpression(pattern: pattern),
              let m = re.firstMatch(in: self, range: NSRange(startIndex..., in: self)), m.numberOfRanges > 1,
              let r = Range(m.range(at: 1), in: self) else { return nil }
        return String(self[r])
    }
}
