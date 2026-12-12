import SwiftUI

/// iOS 17 phone tools (docs/ios17-logs/78-baseband-plan.md sections 27-36): everything that was run by hand on the running
/// phone, as one-click engine commands. Read-only ones just run; the ones that change the running phone (RAM only) ask
/// first in the engine's own dialog.
struct PhoneToolsCard: View {
    @EnvironmentObject var model: AppModel

    private struct Tool: Identifiable {
        let title: String
        let detail: String
        let arguments: [String]
        var id: String { arguments.joined(separator: " ") }
    }

    private let runningReadOnly: [Tool] = [
        Tool(title: "Check phone", detail: "Battery, free RAM space, factory data, modem identity (IMEI present or missing, never the number), the newest activation log lines and the newest activation error.",
             arguments: ["ios17-test", "diag"]),
        Tool(title: "Secure Enclave check", detail: "Stop-rule alarms, lock state, SEP and modem state, the keybag.",
             arguments: ["ios17-test", "sep-check"]),
        Tool(title: "Credential manager probe", detail: "Pings the Secure Enclave's credential manager the way iOS does and through raw commands.",
             arguments: ["ios17-test", "acm-probe"]),
        Tool(title: "System check", detail: "Which services run or crashed, containers, personas and a stackshot (RAM only).",
             arguments: ["ios17-test", "system"]),
        Tool(title: "Save modem file system", detail: "Copies what the modem saved this boot to the Mac (read twice), noting whether it had its IMEI, so it can be given back next boot.",
             arguments: ["ios17-test", "bbfs-save"]),
        Tool(title: "Copy phone logs", detail: "The phone's unified log as a .logarchive and text on this Mac (local only; it can hold personal data).",
             arguments: ["ios17-test", "phone-logs"]),
    ]

    private let runningChanges: [Tool] = [
        Tool(title: "Get modem identity", detail: "Checks the IMEI and saves the modem's file system to the Mac. If the IMEI is missing (boot programs not updated yet), it gives iOS its factory data (read-only), restarts CommCenter (asks first) and waits for it.",
             arguments: ["ios17-test", "modem-identity"]),
        Tool(title: "Mount factory data (read-only)", detail: "The phone's own Hardware volume at /private/var/hardware, as stock iOS mounts it. Read-only.",
             arguments: ["ios17-test", "hardware-ro"]),
        Tool(title: "Give iOS its factory data", detail: "Read-only bind of the phone's own factory data where iOS reads it (as stock iOS's mount step does), so the modem can get its calibration and provisioning. Then restart CommCenter.",
             arguments: ["ios17-test", "fdr-bind"]),
        Tool(title: "Serve saved modem file system", detail: "Gives the modem the newest copy saved while it had its IMEI, then restarts CommCenter. Asks first.",
             arguments: ["ios17-test", "bbfs-serve"]),
        Tool(title: "Restart CommCenter", detail: "iOS starts it again, which power-cycles the modem and asks it for its identity. Asks first.",
             arguments: ["ios17-test", "commcenter-restart"]),
        Tool(title: "Free RAM space", detail: "Empties the location and analytics caches in the RAM /var (iOS rebuilds them). Asks first.",
             arguments: ["ios17-test", "var-trim"]),
    ]

    private let ramdiskTools: [Tool] = [
        Tool(title: "Back up xART", detail: "Read-only copy of the Secure Enclave's storage, read three times and checked.",
             arguments: ["ios17-test", "sep-backup"]),
        Tool(title: "Copy modem file system", detail: "Read-only copy of the phone's own Baseband Data (bbfs/efs1.bin), read twice and compared.",
             arguments: ["ios17-test", "bbfs-capture"]),
        Tool(title: "Copy modem firmware", detail: "Read-only copy of the phone's own personalized modem firmware (Mav13) from its Preboot volume, read twice and compared.",
             arguments: ["ios17-test", "baseband-fw-capture"]),
    ]

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                Text("iOS 17 phone tools").font(.headline)
                Text("For the iOS 17 full system once it is booted (Boot screen), except the last group. Nothing here writes the phone's storage.")
                    .font(.callout).foregroundStyle(.secondary)
                group("Running iOS 17 · read-only", runningReadOnly)
                group("Running iOS 17 · changes RAM only", runningChanges)
                group("iOS 16 SSH ramdisk · read-only", ramdiskTools)
                Label("After any iOS 17 test, don't let the phone start up on its own: force reset straight into DFU. No restore or Finder update without deciding first.",
                      systemImage: "exclamationmark.shield")
                    .font(.caption).foregroundStyle(Theme.warn)
            }
        }
    }

    private func group(_ title: String, _ tools: [Tool]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.subheadline.weight(.semibold)).foregroundStyle(.secondary)
            ForEach(tools) { tool in
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(tool.title).fontWeight(.medium)
                            Text(tool.detail).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button("Run") { model.runEngine(tool.arguments, title: tool.title) }
                            .disabled(model.busy)
                    }
                    ProgressStrip(action: tool.id)
                }
            }
        }
    }
}
