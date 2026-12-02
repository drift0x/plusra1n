import Foundation

/// What the running action shows: a bar and one short line of text.
/// `fraction == nil` is an indeterminate (animated) bar; `0...1` is a determinate bar.
struct StepProgress: Equatable {
    var fraction: Double?
    var statusText: String

    /// "42%" for a determinate bar, nil for an indeterminate one.
    var percentText: String? {
        guard let fraction else { return nil }
        return "\(Int((fraction * 100).rounded()))%"
    }
}

/// Turns the engine's output lines into a `StepProgress`. It is plain Foundation (no UI) so it stays easy to test.
///
/// Understood, in this order:
///  - the engine's overall progress lines: `Progress: 37% · text` (sticky until the next one)
///  - IPSW download lines from firmware.py: `Downloading X: 2.10 / 5.00 GB (42%) at 12.3 MB/s`
///  - any line with a percentage (`42%`, `42.5%`)
///  - stage lines (`step 2 of 5`, `stage 3/9`, `[2/7]`), which keep their fraction until the next stage line
///  - everything else only updates the status text (`Running: gtar …` becomes "Compressing archive…")
struct ProgressTracker {
    private(set) var progress: StepProgress
    private var stageFraction: Double?
    private var percentDriven = false

    init(title: String) {
        progress = StepProgress(fraction: nil, statusText: Self.concise(title))
    }

    /// Feeds one engine line. `isCommand` marks the engine's `Running: …` command lines.
    mutating func ingest(_ raw: String, isCommand: Bool = false) {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        if isCommand {
            leavePercent()
            progress.statusText = Self.commandStatus(text)
        } else if let overall = Self.parseOverall(text) {
            // The engine's own overall progress: a position the bar keeps between command lines.
            stageFraction = overall.fraction
            progress.fraction = overall.fraction
            progress.statusText = overall.status
            percentDriven = false
        } else if let download = Self.parseDownload(text) {
            progress.fraction = download.fraction
            progress.statusText = download.status
            percentDriven = true
        } else if let percent = Self.parsePercent(text) {
            progress.fraction = percent
            progress.statusText = Self.concise(text)
            percentDriven = true
        } else if let stage = Self.parseStage(text) {
            stageFraction = Double(stage.index - 1) / Double(stage.total)
            progress.fraction = stageFraction
            progress.statusText = Self.concise(text)
            percentDriven = false
        } else {
            leavePercent()
            progress.statusText = Self.concise(text)
        }
    }

    /// A stage known from outside the engine's text (the boot stages).
    mutating func setStage(index: Int, total: Int, label: String) {
        guard total > 0, index >= 0 else { return }
        stageFraction = min(Double(index) / Double(total), 1)
        progress.fraction = stageFraction
        progress.statusText = Self.concise(label)
        percentDriven = false
    }

    /// A percentage bar ends with its phase: back to the stage bar if there is one, else indeterminate.
    private mutating func leavePercent() {
        guard percentDriven else { return }
        progress.fraction = stageFraction
        percentDriven = false
    }

    // MARK: parsing

    /// Frequent progress lines stay off the Log (the bar already shows them): IPSW downloads and
    /// percentage ticks such as idevicerestore's `Progress: 42%` or `[=======   ] 42%`.
    static func isTransient(_ text: String) -> Bool {
        if parseDownload(text) != nil { return true }
        guard parsePercent(text) != nil else { return false }
        let lower = text.lowercased()
        if lower.contains("progress") { return true }
        if text.contains("[") && text.contains("]") { return true }
        if lower.contains("complete") && lower.contains("updat") { return true }
        return text.range(of: #"^\s*\d{1,3}(?:\.\d+)?\s?%\s*$"#, options: .regularExpression) != nil
    }

    /// The engine's `Progress: 37% · Uploading root.dmg (1.4 / 3.4 GB)` lines (console.progress).
    static func parseOverall(_ text: String) -> (fraction: Double, status: String)? {
        guard let groups = text.captureGroups(#"^Progress: (\d{1,3})% · (.+)$"#), groups.count >= 3,
              let percent = Double(groups[1]), percent <= 100 else { return nil }
        return (percent / 100, concise(groups[2]) + "…")
    }

    static func parseDownload(_ text: String) -> (fraction: Double, status: String)? {
        let pattern = #"^Downloading (.+?): ([0-9.]+) / ([0-9.]+) GB \((\d+(?:\.\d+)?)%\)(?: at ([0-9.]+ [KMG]B/s))?"#
        guard let groups = text.captureGroups(pattern), groups.count >= 5, let percent = Double(groups[4]) else { return nil }
        let fraction = min(max(percent / 100, 0), 1)
        var status = "Downloading \(groups[1])… \(Int(percent.rounded()))% · \(groups[2]) / \(groups[3]) GB"
        if groups.count > 5, !groups[5].isEmpty { status += " · \(groups[5])" }
        return (fraction, status)
    }

    static func parsePercent(_ text: String) -> Double? {
        guard let groups = text.captureGroups(#"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s?%"#), groups.count >= 2,
              let value = Double(groups[1]), value >= 0, value <= 100 else { return nil }
        return value / 100
    }

    static func parseStage(_ text: String) -> (index: Int, total: Int)? {
        let patterns = [#"(?i)\b(?:step|stage|part)s? (\d+) (?:of|/) (\d+)\b"#, #"^\[(\d+)/(\d+)\]"#]
        for pattern in patterns {
            if let groups = text.captureGroups(pattern), groups.count >= 3,
               let index = Int(groups[1]), let total = Int(groups[2]), total > 0, index >= 1, index <= total {
                return (index, total)
            }
        }
        return nil
    }

    /// `Running: /path/to/gtar --format=posix …` -> "Compressing archive…". Paths and arguments never reach the screen.
    static func commandStatus(_ text: String) -> String {
        let body = text.replacingOccurrences(of: "Running:", with: "").trimmingCharacters(in: .whitespaces)
        let first = body.split(separator: " ").first.map(String.init) ?? ""
        let tool = (first as NSString).lastPathComponent.lowercased()
        let names = ["gtar": "Compressing archive", "tar": "Unpacking archive", "hdiutil": "Working with a disk image",
                     "codesign": "Signing", "curl": "Downloading", "irecovery": "Talking to the phone",
                     "gaster": "Unlocking the bootrom", "ssh": "Running a command on the phone",
                     "scp": "Copying files to the phone", "rsync": "Copying files", "diskutil": "Working with a disk",
                     "unzip": "Extracting"]
        if let friendly = names[tool] { return "\(friendly)…" }
        return tool.isEmpty ? "Working…" : "Running \(tool)…"
    }

    /// One short line: single spaces, cut at 120 characters.
    static func concise(_ text: String) -> String {
        let flat = text.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        return flat.count > 120 ? String(flat.prefix(119)) + "…" : flat
    }
}

extension String {
    /// Capture groups of the first match, index 0 being the whole match. Unmatched optional groups are "".
    func captureGroups(_ pattern: String) -> [String]? {
        guard let regex = try? NSRegularExpression(pattern: pattern),
              let match = regex.firstMatch(in: self, range: NSRange(startIndex..., in: self)) else { return nil }
        return (0..<match.numberOfRanges).map { index in
            Range(match.range(at: index), in: self).map { String(self[$0]) } ?? ""
        }
    }
}
