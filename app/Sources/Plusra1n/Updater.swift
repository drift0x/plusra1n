import AppKit
import CryptoKit
import Foundation
import SwiftUI

/// One release on GitHub that carries a DMG the app can install.
struct ReleaseInfo: Equatable {
    struct Asset: Equatable {
        let id: Int
        let name: String
        let size: Int64
        let updatedAt: Date
        let url: URL
        let sha256: String?
    }
    let tag: String
    let name: String
    let prerelease: Bool
    let pageURL: URL?
    let asset: Asset
    /// From the experimental repo: an unproven test build (offered only when there is no normal update, with a warning).
    var experimental: Bool = false

    var version: String { tag.hasPrefix("v") || tag.hasPrefix("V") ? String(tag.dropFirst()) : tag }
}

enum UpdateError: LocalizedError {
    case message(String)
    var errorDescription: String? { if case .message(let text) = self { return text }; return nil }
}

/// Checks GitHub for a newer Plusra1n and installs it in place: download the DMG, mount it, then hand over to a small
/// detached shell helper that waits for this app to quit, swaps the bundle and opens the new one.
@MainActor
final class Updater: ObservableObject {
    enum Phase: Equatable { case idle, checking, downloading, installing }

    nonisolated static let repo = "drift0x/plusra1n"
    /// Experimental test builds (e.g. the iOS 17 work) live in their own repo, so apps older than 0.1.5, which offer
    /// every pre-release in `repo`, never see them. Versions there are the next normal patch + `-exp.N`.
    nonisolated static let experimentalRepo = "drift0x/plusra1n-experimental"
    /// The running app is an experimental build.
    nonisolated static var runningExperimental: Bool { currentVersion.contains("-exp") }
    /// A same-tag release counts as newer only when its DMG was updated this much after the running build was made
    /// (the DMG is built, checked and uploaded after the app inside it, sometimes hours later).
    nonisolated static let buildTolerance: TimeInterval = 12 * 3600

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var available: ReleaseInfo?
    @Published private(set) var fraction: Double?
    @Published private(set) var status = ""
    /// A note for the banner (up to date, a refusal, a failure). Never an alert: updating must not interrupt anything.
    @Published var message: String?
    @Published private(set) var lastChecked: Date?

    /// Set by AppModel: true while an install, restore or boot is running or waiting.
    var isBusy: () -> Bool = { false }
    private var downloadTask: Task<Void, Never>?

    var isWorking: Bool { phase == .downloading || phase == .installing }

    // MARK: what is running

    nonisolated static var bundle: Bundle { Bundle.main }
    nonisolated static var isAppBundle: Bool { bundle.bundleURL.pathExtension == "app" && bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") != nil }
    nonisolated static var currentVersion: String { (bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "0.0.0" }

    /// Build time: `Plusra1nBuildDate` in Info.plist (written by make-app.sh), else the executable's modification time.
    nonisolated static var buildDate: Date? {
        if let text = bundle.object(forInfoDictionaryKey: "Plusra1nBuildDate") as? String, let date = parseDate(text) { return date }
        guard let url = bundle.executableURL,
              let date = (try? FileManager.default.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date else { return nil }
        return date
    }

    nonisolated static func parseDate(_ text: String) -> Date? {
        let plain = ISO8601DateFormatter()
        if let date = plain.date(from: text) { return date }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return fractional.date(from: text)
    }

    // MARK: remembered installs

    private static let installedKey = "updater.installed"   // [id, updatedAt] of the asset last installed in-app
    private static let pendingKey = "updater.pending"       // the same plus the build it replaced, until that is confirmed

    private static func installedRecord() -> (id: Int, updatedAt: String)? {
        guard let dict = UserDefaults.standard.dictionary(forKey: installedKey),
              let id = dict["id"] as? Int, let at = dict["updatedAt"] as? String else { return nil }
        return (id, at)
    }

    /// A pending install becomes the installed record once the app that is running differs from the one it replaced;
    /// if it is the same build the swap failed, so the update stays offered.
    private func settlePending() {
        let defaults = UserDefaults.standard
        guard let pending = defaults.dictionary(forKey: Self.pendingKey) else { return }
        defaults.removeObject(forKey: Self.pendingKey)
        let build = Self.buildDate.map { String(Int($0.timeIntervalSince1970)) } ?? ""
        let changed = (pending["fromVersion"] as? String) != Self.currentVersion || (pending["fromBuild"] as? String) != build
        if changed, let id = pending["id"] as? Int, let at = pending["updatedAt"] as? String {
            defaults.set(["id": id, "updatedAt": at], forKey: Self.installedKey)
        }
    }

    // MARK: checking

    /// Silent check at launch: never shows an error (offline is normal).
    func checkOnLaunch() {
        settlePending()
        guard Self.isAppBundle else { return }
        Task { await check(silent: true) }
    }

    func check(silent: Bool = false) async {
        guard phase == .idle else { return }
        if !Self.isAppBundle {
            if !silent { message = "This is a development build, which has no updates to install." }
            return
        }
        phase = .checking
        if !silent { message = nil }
        defer { phase = .idle; lastChecked = Date() }
        do {
            let releases = try await Self.fetchReleases()
            // A failed experimental check never hides a normal update or stops the check.
            let experimental = (try? await Self.fetchReleases(repo: Self.experimentalRepo, experimental: true)) ?? []
            if let latest = Self.newest(of: releases), Self.isUpdate(latest) {
                withAnimation(.easeInOut(duration: 0.25)) { available = latest; message = nil }
            } else if let test = Self.newest(of: experimental), Self.isUpdate(test), !silent || Self.runningExperimental {
                // Up to date on the normal builds: say an experimental one exists instead of "up to date" (at launch
                // only when already running an experimental build). Installing it asks first.
                withAnimation(.easeInOut(duration: 0.25)) { available = test; message = nil }
            } else if releases.isEmpty && experimental.isEmpty {
                available = nil
                if !silent { message = "No release with a download was found." }
            } else {
                available = nil
                if !silent { message = "Plusra1n \(Self.currentVersion) is up to date." }
            }
        } catch {
            if !silent { message = "Couldn't check for updates: \(error.localizedDescription)" }
        }
    }

    private struct APIRelease: Decodable {
        struct APIAsset: Decodable {
            let id: Int, name: String, size: Int64, updated_at: String, browser_download_url: String, digest: String?
        }
        let tag_name: String, name: String?, draft: Bool, prerelease: Bool, html_url: String?, assets: [APIAsset]
    }

    nonisolated static func fetchReleases(repo: String = Updater.repo, experimental: Bool = false) async throws -> [ReleaseInfo] {
        // /releases, not /releases/latest: "latest" skips pre-releases, and Plusra1n publishes those.
        var request = URLRequest(url: URL(string: "https://api.github.com/repos/\(repo)/releases?per_page=30")!)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("Plusra1n/\(currentVersion)", forHTTPHeaderField: "User-Agent")
        request.timeoutInterval = 20
        let (data, response) = try await URLSession.shared.data(for: request)
        if let http = response as? HTTPURLResponse, http.statusCode != 200 {
            if http.statusCode == 403 || http.statusCode == 429 {
                throw UpdateError.message("GitHub is limiting update checks right now. Try again in an hour.")
            }
            throw UpdateError.message("Couldn't check for updates (GitHub answered \(http.statusCode)). Try again later.")
        }
        let decoded = try JSONDecoder().decode([APIRelease].self, from: data)
        return decoded.compactMap { release in
            guard !release.draft else { return nil }
            let dmgs = release.assets.filter { $0.name.lowercased().hasSuffix(".dmg") }
            guard let pick = dmgs.first(where: { $0.name.lowercased().hasPrefix("plusra1n") }) ?? dmgs.first,
                  let url = URL(string: pick.browser_download_url), let updated = parseDate(pick.updated_at) else { return nil }
            let sha = pick.digest.flatMap { $0.hasPrefix("sha256:") ? String($0.dropFirst(7)) : nil }
            return ReleaseInfo(tag: release.tag_name, name: release.name ?? release.tag_name, prerelease: release.prerelease,
                               pageURL: release.html_url.flatMap(URL.init(string:)),
                               asset: .init(id: pick.id, name: pick.name, size: pick.size, updatedAt: updated, url: url, sha256: sha),
                               experimental: experimental)
        }
    }

    /// Highest version wins; among equal versions the most recently updated DMG.
    nonisolated static func newest(of releases: [ReleaseInfo]) -> ReleaseInfo? {
        releases.max { a, b in
            let order = compareVersions(a.version, b.version)
            return order != 0 ? order < 0 : a.asset.updatedAt < b.asset.updatedAt
        }
    }

    static func isUpdate(_ release: ReleaseInfo) -> Bool {
        if let done = installedRecord(), done.id == release.asset.id,
           done.updatedAt == ISO8601DateFormatter().string(from: release.asset.updatedAt) { return false }
        let order = compareVersions(release.version, currentVersion)
        if order != 0 { return order > 0 }
        guard let built = buildDate else { return false }
        return release.asset.updatedAt.timeIntervalSince(built) > buildTolerance
    }

    /// Semantic version order: numeric parts first, then a pre-release suffix ranks below the plain release. -1, 0 or 1.
    nonisolated static func compareVersions(_ a: String, _ b: String) -> Int {
        func parts(_ text: String) -> (nums: [Int], pre: String?) {
            var core = text.trimmingCharacters(in: .whitespaces)
            if core.hasPrefix("v") || core.hasPrefix("V") { core.removeFirst() }
            core = core.split(separator: "+", maxSplits: 1).first.map(String.init) ?? core
            let halves = core.split(separator: "-", maxSplits: 1).map(String.init)
            let nums = (halves.first ?? "").split(separator: ".").map { Int($0.prefix { $0.isNumber }) ?? 0 }
            return (nums, halves.count > 1 ? halves[1] : nil)
        }
        let x = parts(a), y = parts(b)
        for i in 0..<max(x.nums.count, y.nums.count) {
            let l = i < x.nums.count ? x.nums[i] : 0, r = i < y.nums.count ? y.nums[i] : 0
            if l != r { return l < r ? -1 : 1 }
        }
        switch (x.pre, y.pre) {
        case (nil, nil): return 0
        case (nil, _): return 1
        case (_, nil): return -1
        case let (l?, r?): return l == r ? 0 : (l.compare(r, options: .numeric) == .orderedAscending ? -1 : 1)
        }
    }

    // MARK: installing

    func cancelDownload() { downloadTask?.cancel() }

    func updateNow() {
        guard phase == .idle, let release = available else { return }
        if isBusy() {
            message = "Finish the active operation before updating."
            return
        }
        guard Self.isAppBundle else { message = "This is a development build; it can't update itself."; return }
        if release.experimental {
            let alert = NSAlert()
            alert.alertStyle = .warning
            alert.messageText = "Install experimental build \(release.tag)?"
            alert.informativeText = "This is an experimental test build (for example the iOS 17 work). It is unproven, may not "
                + "boot the phone, and is not for everyday use. A newer normal build replaces it as soon as one is released."
            alert.addButton(withTitle: "Install Experimental")
            alert.addButton(withTitle: "Cancel")
            guard alert.runModal() == .alertFirstButtonReturn else { return }
        }
        message = nil
        downloadTask = Task { await install(release) }
    }

    private func install(_ release: ReleaseInfo) async {
        let tmp: URL
        do { tmp = try Self.makeTempDir() } catch { message = "Couldn't create a temporary folder: \(error.localizedDescription)"; return }
        var mountPoint: String?
        func abort(_ text: String?) async {
            if let mountPoint { _ = try? await Self.run("/usr/bin/hdiutil", ["detach", mountPoint, "-force", "-quiet"]) }
            try? FileManager.default.removeItem(at: tmp)
            withAnimation { phase = .idle; fraction = nil; status = "" }
            if let text { message = text }
        }
        do {
            // 1. Download with live progress.
            withAnimation { phase = .downloading; fraction = 0; status = "Downloading \(release.asset.name)…" }
            let dmg = tmp.appendingPathComponent(release.asset.name.replacingOccurrences(of: "/", with: "_"))
            try await Self.download(release.asset.url, to: dmg) { [weak self] received, total in
                Task { @MainActor in
                    guard let self, self.phase == .downloading else { return }
                    let expected = total > 0 ? total : release.asset.size
                    self.fraction = expected > 0 ? min(1, Double(received) / Double(expected)) : nil
                    let mb = { (n: Int64) in String(format: "%.0f", Double(n) / 1_048_576) }
                    self.status = expected > 0 ? "Downloading… \(mb(received)) of \(mb(expected)) MB" : "Downloading… \(mb(received)) MB"
                }
            }
            if Task.isCancelled { throw CancellationError() }

            // 2. Check the file is the one GitHub published.
            withAnimation { phase = .installing; fraction = nil; status = "Verifying download…" }
            let size = (try? FileManager.default.attributesOfItem(atPath: dmg.path))?[.size] as? Int64 ?? 0
            if release.asset.size > 0, size != release.asset.size {
                throw UpdateError.message("The download is incomplete (\(size) of \(release.asset.size) bytes).")
            }
            if let expected = release.asset.sha256 {
                let actual = try await Self.sha256(of: dmg)
                if actual.lowercased() != expected.lowercased() { throw UpdateError.message("The download's checksum doesn't match the release.") }
            }

            // 3. Mount quietly and find the app.
            status = "Opening the disk image…"
            let attach = try await Self.run("/usr/bin/hdiutil", ["attach", "-nobrowse", "-readonly", "-noautoopen", "-plist", dmg.path])
            guard attach.status == 0, let mount = Self.mountPoint(fromPlist: attach.out) else {
                throw UpdateError.message("Couldn't open the downloaded disk image. \(attach.err)")
            }
            mountPoint = mount
            let newApp = URL(fileURLWithPath: mount).appendingPathComponent("Plusra1n.app")
            let executable = newApp.appendingPathComponent("Contents/MacOS/Plusra1n")
            guard FileManager.default.isExecutableFile(atPath: executable.path),
                  FileManager.default.fileExists(atPath: newApp.appendingPathComponent("Contents/Info.plist").path) else {
                throw UpdateError.message("The disk image doesn't contain a valid Plusra1n.app.")
            }

            // 4. Decide where the new copy goes.
            let target = Self.installTarget()
            if target.movesToApplications {
                let confirmed = Self.confirm(
                    title: "Install the update into Applications?",
                    text: "Plusra1n is running from a place it can't update (a disk image, a read-only or protected folder). The new version will be installed as \(target.destination.path) and opened from there."
                        + (target.needsAdmin ? " macOS will ask for your password." : ""),
                    button: "Install")
                if !confirmed { await abort("Update cancelled."); return }
            } else if target.needsAdmin {
                if !Self.confirm(title: "Administrator password needed",
                                 text: "Plusra1n lives in a folder only an administrator can change, so macOS will ask for your password to finish the update.",
                                 button: "Continue") { await abort("Update cancelled."); return }
            }
            if isBusy() { await abort("Finish the active operation before updating."); return }

            // 5. Hand over to the helper, remember what we installed, and quit so it can swap the bundle.
            status = "Restarting to finish the update…"
            try Self.launchHelper(tmp: tmp, mountPoint: mount, newApp: newApp, target: target)
            Self.rememberPending(release)
            try? await Task.sleep(nanoseconds: 400_000_000)
            NSApplication.shared.terminate(nil)
        } catch is CancellationError {
            await abort("Update cancelled.")
        } catch let error as URLError where error.code == .cancelled {
            await abort("Update cancelled.")
        } catch {
            await abort("Update failed: \(error.localizedDescription)")
        }
    }

    private static func rememberPending(_ release: ReleaseInfo) {
        let build = buildDate.map { String(Int($0.timeIntervalSince1970)) } ?? ""
        UserDefaults.standard.set([
            "id": release.asset.id,
            "updatedAt": ISO8601DateFormatter().string(from: release.asset.updatedAt),
            "fromVersion": currentVersion, "fromBuild": build,
        ] as [String: Any], forKey: pendingKey)
    }

    // MARK: where the app lives

    struct InstallTarget {
        let destination: URL
        let movesToApplications: Bool
        let needsAdmin: Bool
    }

    /// The running bundle when its folder is writable; otherwise /Applications/Plusra1n.app (running from a mounted
    /// DMG, a translocated copy or a protected folder).
    static func installTarget() -> InstallTarget {
        let fm = FileManager.default
        let running = bundle.bundleURL.standardizedFileURL
        let parent = running.deletingLastPathComponent()
        let readOnlyPlace = running.path.hasPrefix("/Volumes/") || running.path.contains("/AppTranslocation/")
        if !readOnlyPlace {
            // A normal folder: update in place, with a password prompt when only an administrator can write there.
            let writable = fm.isWritableFile(atPath: parent.path) && fm.isWritableFile(atPath: running.path)
            return InstallTarget(destination: running, movesToApplications: false, needsAdmin: !writable)
        }
        let dest = URL(fileURLWithPath: "/Applications/Plusra1n.app")
        let writable = fm.isWritableFile(atPath: "/Applications") && (!fm.fileExists(atPath: dest.path) || fm.isWritableFile(atPath: dest.path))
        return InstallTarget(destination: dest, movesToApplications: true, needsAdmin: !writable)
    }

    private static func confirm(title: String, text: String, button: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: button)
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }

    // MARK: helper script

    /// Two scripts run after the app quits. `swap.sh` replaces the bundle (and is what runs with administrator rights
    /// when needed); `update.sh` waits for this process, runs the swap, cleans up and reopens the app.
    private static func launchHelper(tmp: URL, mountPoint: String, newApp: URL, target: InstallTarget) throws {
        let swap = """
        #!/bin/sh
        # usage: swap.sh <new app> <destination> <owner uid>
        set -e
        SRC="$1"; DEST="$2"; OWNER="$3"
        rm -rf "$DEST.new" "$DEST.old"
        /usr/bin/ditto "$SRC" "$DEST.new"
        [ -x "$DEST.new/Contents/MacOS/Plusra1n" ]
        if [ "$(id -u)" = "0" ]; then chown -R "$OWNER" "$DEST.new"; fi
        /usr/bin/xattr -dr com.apple.quarantine "$DEST.new" 2>/dev/null || true
        if [ -e "$DEST" ]; then mv "$DEST" "$DEST.old"; fi
        if ! mv "$DEST.new" "$DEST"; then
          if [ -e "$DEST.old" ]; then mv "$DEST.old" "$DEST"; fi
          exit 1
        fi
        rm -rf "$DEST.old"
        /usr/bin/xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true

        """
        let update = """
        #!/bin/sh
        # usage: update.sh <pid> <mount point> <new app> <destination> <temp dir> <admin 0|1> <owner uid>
        PID="$1"; MNT="$2"; SRC="$3"; DEST="$4"; TMP="$5"; ADMIN="$6"; OWNER="$7"
        exec >> /tmp/plusra1n-update.log 2>&1
        echo "--- $(date) update to $DEST"
        n=0
        while kill -0 "$PID" 2>/dev/null && [ "$n" -lt 300 ]; do sleep 0.2; n=$((n + 1)); done
        if [ "$ADMIN" = "1" ]; then
          /usr/bin/osascript -e 'on run argv' \\
            -e 'do shell script "/bin/sh " & quoted form of (item 1 of argv) & " " & quoted form of (item 2 of argv) & " " & quoted form of (item 3 of argv) & " " & quoted form of (item 4 of argv) with administrator privileges' \\
            -e 'end run' "$TMP/swap.sh" "$SRC" "$DEST" "$OWNER"
        else
          /bin/sh "$TMP/swap.sh" "$SRC" "$DEST" "$OWNER"
        fi
        echo "swap exit $?"
        /usr/bin/xattr -dr com.apple.quarantine "$DEST" 2>/dev/null
        /usr/bin/hdiutil detach "$MNT" -quiet || /usr/bin/hdiutil detach "$MNT" -force -quiet
        rm -rf "$TMP"
        /usr/bin/open -n "$DEST"

        """
        let swapURL = tmp.appendingPathComponent("swap.sh"), updateURL = tmp.appendingPathComponent("update.sh")
        try swap.write(to: swapURL, atomically: true, encoding: .utf8)
        try update.write(to: updateURL, atomically: true, encoding: .utf8)
        for url in [swapURL, updateURL] { try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path) }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/nohup")
        process.arguments = ["/bin/sh", updateURL.path, String(ProcessInfo.processInfo.processIdentifier), mountPoint, newApp.path,
                             target.destination.path, tmp.path, target.needsAdmin ? "1" : "0", String(getuid())]
        // update.sh takes <pid> <mnt> <src> <dest> <tmp> <admin> <uid>; keep the order in sync with its usage line.
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
    }

    // MARK: plumbing

    private static func makeTempDir() throws -> URL {
        var template = Array("/tmp/plusra1n-update-XXXXXX".utf8CString)
        guard mkdtemp(&template) != nil else { throw UpdateError.message("mkdtemp failed (errno \(errno)).") }
        return URL(fileURLWithPath: String(cString: template))
    }

    struct CommandResult { let status: Int32; let out: Data; let err: String }

    nonisolated static func run(_ executable: String, _ arguments: [String]) async throws -> CommandResult {
        try await Task.detached {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: executable)
            process.arguments = arguments
            let out = Pipe(), err = Pipe()
            process.standardOutput = out
            process.standardError = err
            try process.run()
            let data = out.fileHandleForReading.readDataToEndOfFile()
            let errData = err.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            return CommandResult(status: process.terminationStatus, out: data,
                                 err: String(decoding: errData, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines))
        }.value
    }

    nonisolated static func mountPoint(fromPlist data: Data) -> String? {
        guard let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let entities = plist["system-entities"] as? [[String: Any]] else { return nil }
        return entities.compactMap { $0["mount-point"] as? String }.first
    }

    nonisolated static func sha256(of url: URL) async throws -> String {
        try await Task.detached {
            let handle = try FileHandle(forReadingFrom: url)
            defer { try? handle.close() }
            var hasher = SHA256()
            while let chunk = try handle.read(upToCount: 4 << 20), !chunk.isEmpty { hasher.update(data: chunk) }
            return hasher.finalize().map { String(format: "%02x", $0) }.joined()
        }.value
    }

    nonisolated static func download(_ url: URL, to destination: URL, progress: @escaping @Sendable (Int64, Int64) -> Void) async throws {
        let delegate = DownloadDelegate(destination: destination, progress: progress)
        let session = URLSession(configuration: .ephemeral, delegate: delegate, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url: url)
        request.setValue("Plusra1n/\(currentVersion)", forHTTPHeaderField: "User-Agent")
        request.timeoutInterval = 60
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
                delegate.start(session.downloadTask(with: request), continuation)
            }
        } onCancel: { delegate.cancel() }
    }
}

private final class DownloadDelegate: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    private let destination: URL
    private let progress: @Sendable (Int64, Int64) -> Void
    private let lock = NSLock()
    private var continuation: CheckedContinuation<Void, Error>?
    private var task: URLSessionDownloadTask?
    private var cancelled = false
    private var moveError: Error?

    init(destination: URL, progress: @escaping @Sendable (Int64, Int64) -> Void) {
        self.destination = destination
        self.progress = progress
    }

    func start(_ task: URLSessionDownloadTask, _ continuation: CheckedContinuation<Void, Error>) {
        lock.lock(); self.task = task; self.continuation = continuation; let stop = cancelled; lock.unlock()
        if stop { task.cancel() } else { task.resume() }
    }

    func cancel() {
        lock.lock(); cancelled = true; let task = task; lock.unlock()
        task?.cancel()
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        progress(totalBytesWritten, totalBytesExpectedToWrite)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        // The temporary file disappears when this returns, so it is moved here.
        do {
            if let http = downloadTask.response as? HTTPURLResponse, http.statusCode != 200 {
                throw UpdateError.message("The download failed (HTTP \(http.statusCode)).")
            }
            try? FileManager.default.removeItem(at: destination)
            try FileManager.default.moveItem(at: location, to: destination)
        } catch {
            lock.lock(); moveError = error; lock.unlock()
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let continuation = self.continuation, failure = error ?? moveError
        self.continuation = nil
        lock.unlock()
        if let failure { continuation?.resume(throwing: failure) } else { continuation?.resume() }
    }
}
