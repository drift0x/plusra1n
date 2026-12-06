import Foundation

/// Everything the UI needs from the Python engine. Today `MockBackend` fakes it;
/// wiring the app means writing `RunShBackend`, which runs
/// `./run.sh --target <build> <command>` and parses its output and `work/` JSON.
protocol Plusra1nBackend {
    func deviceState() async -> DeviceState
    func boot(target: PortTarget, verbose: Bool, log: @escaping (LogLine) -> Void) async throws
    /// Mac-side builds a target needs before its boot (PortTarget.prepare). Never touches the phone.
    func prepare(target: PortTarget, log: @escaping (LogLine) -> Void) async throws
    /// One engine command on a given build folder of the phone's board (e.g. the iOS 17 tests on 20B82).
    func command(_ arguments: [String], build: String, target: PortTarget, log: @escaping (LogLine) -> Void) async throws
    func run(step: InstallStep, target: PortTarget, log: @escaping (LogLine) -> Void) async throws
    func setExtra(_ extra: Extra, enabled: Bool, target: PortTarget, log: @escaping (LogLine) -> Void) async throws
    func survey(target: PortTarget) async throws -> [SurveyRow]
    func kernelProgress(target: PortTarget) async -> (ported: Int, total: Int, held: Int)
    /// Engine stages already recorded for this target (state.json), with when they ran.
    func completedStages(target: PortTarget) async -> [String: Date]
    /// Read-only check that the phone is on a responsive 16.1 ramdisk (ramdisk repairs can run).
    func ramdiskReadiness(target: PortTarget, expect: String) async -> RamdiskReadiness
    /// The Apple-apps repair record (empty when it never ran).
    func appRepair(target: PortTarget) async -> AppRepairStatus
    /// Extras the engine has recorded as installed.
    func installedExtras(target: PortTarget) async -> Set<String>
    /// Startup check. Empty when the engine, its tools and the boot files are all in place.
    func problems() async -> [String]
    /// Live phone console: streams records until the task is cancelled (then the engine stops and saves its file).
    func streamConsole(target: PortTarget, record: @escaping (ConsoleRecord) -> Void) async throws
    /// Folder where the engine saves console sessions (any session, terminal or app); nil if there is none.
    func consoleFolder(target: PortTarget) -> URL?
    /// Erase-restores the iPhone to stock iOS 15.8.8 with idevicerestore when it is installed.
    /// `ipswPath` is a user-chosen local IPSW; when it is nil the engine uses a bundled 15.8.8 IPSW if
    /// present, otherwise downloads the latest signed IPSW from Apple (`-l`).
    /// Returns `.openedFinder` (not a failure) when the tool is missing and Finder was opened instead.
    func restoreStock(ipswPath: String?, log: @escaping (LogLine) -> Void) async throws -> RestoreStockResult
    /// The phone's board as last seen over USB (N66AP / N66MAP); nil until a phone has been seen.
    var detectedBoard: String? { get }
}

extension Plusra1nBackend {
    var detectedBoard: String? { nil }
    func passcodeSet() async -> Bool? { nil }
}

struct BackendError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

/// Outcome of Restore to stock iOS 15.8.8. `.openedFinder` is a successful fallback, not a failure.
/// When Finder was opened after the user picked a local IPSW, `ipswPath` is that file so the app can
/// tell them to Option-click Restore iPhone… and choose it.
enum RestoreStockResult: Equatable {
    case completed
    case openedFinder(ipswPath: String?)
}

/// Fake engine with realistic timings so every screen can be built and tested
/// before the real port works. Nothing here touches USB or the phone.
final class MockBackend: Plusra1nBackend {
    private var fakeDevice: DeviceState = .normal(name: "iPhone 6s Plus", version: "iOS 15.8.8")

    func cycleDeviceForDemo() {
        switch fakeDevice {
        case .none: fakeDevice = .normal(name: "iPhone 6s Plus", version: "iOS 15.8.8")
        case .normal: fakeDevice = .dfu
        case .dfu, .recovery, .booting: fakeDevice = .none
        }
    }

    func deviceState() async -> DeviceState { fakeDevice }

    func consoleFolder(target: PortTarget) -> URL? { nil }

    /// Preview: a short fake boot log, a SEP start, then the phone "stops answering" mid-line.
    func streamConsole(target: PortTarget, record: @escaping (ConsoleRecord) -> Void) async throws {
        record(.status(state: "file", text: "/tmp/console-preview.log"))
        record(.status(state: "waiting", text: "Waiting for the phone to answer over USB SSH…"))
        try await Task.sleep(nanoseconds: 800_000_000)
        record(.status(state: "connected", text: "Connected; reading the kernel log with /usr/local/bin/plusra1n-dmesg"))
        let lines = ["AppleSEPManager::start", "AppleSEPBooter::_bootAction: SEP accepted Tz0", "SEP booting",
                     "AppleSEPBooter::_bootAction: SEP accepted IMG4", "AppleSEPManager starting trace boot timer",
                     "AppleSEPManager::_notifyOSActiveGated(): SEP/OS is alive",
                     "AppleSEPARTStorage::handle_first_connected(): Sending MANIFEST with timeout"]
        var t = 55.65
        for line in lines {
            try await Task.sleep(nanoseconds: 450_000_000)
            t += 0.31
            record(.line(String(format: "[%10.6f]: ", t) + line))
        }
        record(.partial(String(format: "[%10.6f]: ", t + 0.2) + "AppleKeyStore: wai"))
        record(.status(state: "lost", text: "The phone stopped answering. Last line: AppleKeyStore: wai"))
        record(.status(state: "waiting", text: "Waiting for the phone to answer over USB SSH…"))
        while !Task.isCancelled { try await Task.sleep(nanoseconds: 500_000_000) }
    }

    func command(_ arguments: [String], build: String, target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        log(LogLine(text: "(preview) ./run.sh --target n66ap-\(build) " + arguments.joined(separator: " "), tone: .info))
    }

    func prepare(target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        for call in target.prepare { log(LogLine(text: "(preview) ./run.sh --target n66ap-\(call.build) " + call.arguments.joined(separator: " "), tone: .info)) }
    }

    func boot(target: PortTarget, verbose: Bool, log: @escaping (LogLine) -> Void) async throws {
        guard fakeDevice == .dfu else { throw BackendError(message: "The iPhone isn't in DFU mode yet.") }
        if target.status == .planned {
            throw BackendError(message: "\(target.version) doesn't boot yet — it's still being ported.")
        }
        let steps = ["Running checkm8 (gaster pwn)", "Sending iBSS", "Sending iBEC", "Sending DeviceTree",
                     "Sending TrustCache", "Sending SEP", "Sending kernelcache", "bootx"]
        for step in steps {
            fakeDevice = .booting(step: step)
            log(LogLine(text: step, tone: .info))
            try await Task.sleep(nanoseconds: 500_000_000)
        }
        fakeDevice = .normal(name: "iPhone 6s Plus", version: target.version)
        log(LogLine(text: verbose
                    ? "Handed off to \(target.version). Watch the phone for verbose boot text."
                    : "Handed off to \(target.version). Watch the phone for the Apple logo.", tone: .success))
    }

    func run(step: InstallStep, target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        log(LogLine(text: "./run.sh --target \(target.engineTarget(board: "N66AP")) \(step.id)", tone: .info))  // the mock fakes an N66AP
        try await Task.sleep(nanoseconds: 900_000_000)
        if target.status == .research && step.id == "kernel-build" {
            // Mirrors the real n66ap recipe: NB1-NB6 build (unverified), NB7 is held.
            for stage in ["NB1", "NB2", "NB3", "NB4", "NB5", "NB6"] {
                log(LogLine(text: "RESEARCH: stage \(stage) built UNVERIFIED. Boot-test before pinning.", tone: .warning))
                try await Task.sleep(nanoseconds: 150_000_000)
            }
            throw BackendError(message: "Stage NB7 is held until the firmware-validation decision. Kernel built through NB6.")
        }
        if step.id == "prepare" {      // preview of a download bar
            for percent in stride(from: 10, through: 90, by: 20) {
                let got = 5.0 * Double(percent) / 100
                log(LogLine(text: String(format: "Downloading iPhone_5.5_15.8.8.ipsw: %.2f / 5.00 GB (%d%%) at 11.8 MB/s", got, percent), tone: .info))
                try await Task.sleep(nanoseconds: 400_000_000)
            }
        }
        log(LogLine(text: "\(step.title) finished.", tone: .success))
    }

    func restoreStock(ipswPath: String?, log: @escaping (LogLine) -> Void) async throws -> RestoreStockResult {
        if let ipswPath, !ipswPath.isEmpty {
            log(LogLine(text: "idevicerestore -y -e \(URL(fileURLWithPath: ipswPath).lastPathComponent) (preview)", tone: .info))
        } else {
            log(LogLine(text: "idevicerestore -y -e (preview)", tone: .info))
        }
        for percent in stride(from: 10, through: 100, by: 18) {
            log(LogLine(text: "Progress: \(percent)%", tone: .info))
            try await Task.sleep(nanoseconds: 350_000_000)
        }
        log(LogLine(text: "Restore to stock iOS 15.8.8 finished (preview).", tone: .success))
        return .completed
    }

    func setExtra(_ extra: Extra, enabled: Bool, target: PortTarget, log: @escaping (LogLine) -> Void) async throws {
        guard extra.available else { throw BackendError(message: "\(extra.title) isn't available yet.") }
        try await Task.sleep(nanoseconds: 600_000_000)
        log(LogLine(text: "\(extra.title) \(enabled ? "installed (backups kept)" : "removed (originals restored)").",
                    tone: .success))
    }

    func survey(target: PortTarget) async throws -> [SurveyRow] {
        try await Task.sleep(nanoseconds: 700_000_000)
        // Mirrors work/targets/n66ap-20B82/survey.json for the drafted recipe (2026-11-29).
        return [
            SurveyRow(stage: "NT1", driver: "AppleD2255PMU", slot: "AppleD2365PMU", verdict: .portable),
            SurveyRow(stage: "NT2", driver: "AppleChestnutDisplayPMU", slot: "AppleBasebandN61", verdict: .portable),
            SurveyRow(stage: "NT3", driver: "ApplePinotLCD", slot: "usb.cdc.acm", verdict: .portable),
            SurveyRow(stage: "NT4", driver: "AppleMultitouchSPIN66", slot: "(personality only)", verdict: .portable),
            SurveyRow(stage: "NT5", driver: "AppleSN2400Charger", slot: "AppleOrion", verdict: .portable),
            SurveyRow(stage: "NT6", driver: "AppleCS42L71Audio", slot: "AppleDPDisplay", verdict: .portable),
            SurveyRow(stage: "NT7", driver: "AppleCS35L19Amp", slot: "AppleCS42L81Audio", verdict: .portable),
        ]
    }

    func completedStages(target: PortTarget) async -> [String: Date] { [:] }
    func installedExtras(target: PortTarget) async -> Set<String> { [] }
    func problems() async -> [String] { [] }

    func ramdiskReadiness(target: PortTarget, expect: String) async -> RamdiskReadiness {
        RamdiskReadiness(state: .ready, detail: "Ramdisk is up and responsive.")
    }

    func appRepair(target: PortTarget) async -> AppRepairStatus {
        ProcessInfo.processInfo.environment["PLUSRA1N_DEMO_STATE"] == "repaired"
            ? AppRepairStatus(replaced: ["Tips.app", "Stocks.app", "MobileCal.app", "Weather.app"], at: Date()) : AppRepairStatus()
    }

    func kernelProgress(target: PortTarget) async -> (ported: Int, total: Int, held: Int) {
        // Real count: "ported": true in profiles/targets/<target>/kernel-stages.json (6 of 14 for n66ap).
        switch target.status {
        case .working: return (1, 1, 0)
        case .research: return (6, 14, 0)
        default: return (0, 0, 0)
        }
    }
}
