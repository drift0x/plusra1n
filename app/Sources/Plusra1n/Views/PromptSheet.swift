import SwiftUI

/// The engine is asking something. One clear dialog with named buttons; clicking the action button sends the
/// engine's confirmation phrase for the user. Destructive actions get a red button.
struct PromptSheet: View {
    @EnvironmentObject var model: AppModel
    let prompt: EnginePrompt

    private var phrase: String? {
        if case .phrase(let p) = prompt.kind { return p }
        return nil
    }

    /// The engine's own sentence about this action (the line just before the prompt), shown as the question.
    private var summary: String {
        prompt.context.last(where: { !$0.hasPrefix("Type") && !$0.trimmingCharacters(in: .whitespaces).isEmpty })
            ?? prompt.question
    }

    private var details: [String] {
        Array(prompt.context.dropLast().suffix(6)).filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
    }

    var body: some View {
        let action = phrase.map(ConfirmAction.init(phrase:))
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Image(systemName: action?.destructive == true ? "exclamationmark.triangle.fill" : "questionmark.circle.fill")
                    .font(.system(size: 30))
                    .foregroundStyle(action?.destructive == true ? Color.red : Theme.accent)
                Text(action?.title ?? "Quick question").font(.title2.weight(.semibold))
            }
            if action?.attestation == true {
                Text("Before installing, check that all of this is true:").font(.body)
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(ConfirmAction.attestations, id: \.phrase) { item in
                        Label(item.text, systemImage: "checkmark.circle").foregroundStyle(.primary)
                    }
                }
                .padding(.leading, 4)
            } else {
                Text(summary).font(.body)
            }
            if !details.isEmpty && action?.attestation != true {
                DisclosureGroup("Details") {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(Array(details.enumerated()), id: \.offset) { _, line in
                            Text(line).font(.callout.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .font(.callout)
            }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { model.answer(nil) }
                    .keyboardShortcut(.cancelAction)
                if let phrase, let action, action.attestation {
                    Button("All of this is true") { model.acceptAttestations(); model.answer(phrase) }
                        .buttonStyle(.borderedProminent).tint(Theme.accent)
                        .keyboardShortcut(.defaultAction)
                } else if let phrase, let action {
                    Button(action.button, role: action.destructive ? .destructive : nil) { model.answer(phrase) }
                        .buttonStyle(.borderedProminent)
                        .tint(action.destructive ? .red : Theme.accent)
                        .keyboardShortcut(action.destructive ? nil : .defaultAction)
                } else {
                    Button("No") { model.answer("n") }
                    Button("Yes") { model.answer("y") }
                        .buttonStyle(.borderedProminent)
                        .keyboardShortcut(.defaultAction)
                }
            }
        }
        .padding(24)
        .frame(width: 480)
        .interactiveDismissDisabled()
    }
}

/// Friendly names for the engine's confirmation phrases. Unknown phrases still work (generic "Continue").
struct ConfirmAction {
    let title: String
    let button: String
    let destructive: Bool

    /// Your Boot/Run click already confirmed these (RAM-only boots, read-only captures): no dialog.
    var automatic: Bool { ConfirmAction.automaticPhrases.contains(phrase) }
    /// The setup checks: one grouped dialog, then the rest are answered from it.
    var attestation: Bool { ConfirmAction.attestations.contains(where: { $0.phrase == phrase }) }
    private(set) var phrase = ""

    static let automaticPhrases: Set<String> = ["BOOT IOS16", "BOOT IOS16 RAMDISK", "BOOT STOCK RAMDISK", "BOOT RAMDISK", "CAPTURE STOCK SEP",
                                                "BOOT IOS17"]
    static let attestations: [(phrase: String, text: String)] = [
        ("iPhone8,2", "The phone is an iPhone 6s Plus (iPhone8,2)"),
        ("15.8.8", "It was just fully restored to iOS 15.8.8"),
        ("ACTIVATED", "iOS is activated and setup is finished"),
        ("NO PASSCODE", "No passcode is set"),
        ("NO IMPORTANT DATA", "Nothing important is on it"),
        ("RESTORE READY", "You can restore it with a Mac if something fails"),
        ("I ACCEPT", "You accept that this is experimental"),
    ]

    init(phrase: String) {
        defer { self.phrase = phrase }
        switch phrase {
        case "BOOT IOS16": (title, button, destructive) = ("Boot iOS 16", "Boot", false)
        case "BOOT IOS16 RAMDISK": (title, button, destructive) = ("Boot the iOS 16 ramdisk", "Boot", false)
        case "BOOT STOCK RAMDISK": (title, button, destructive) = ("Boot the stock ramdisk", "Boot", false)
        case "BOOT RAMDISK": (title, button, destructive) = ("Boot the ramdisk", "Boot", false)
        case "CAPTURE STOCK SEP": (title, button, destructive) = ("Capture device files", "Capture", false)
        case "MOUNT FILESYSTEMS": (title, button, destructive) = ("Mount the phone's volumes", "Mount", false)
        case "INSTALL DISK1S8": (title, button, destructive) = ("Install iOS 16", "Install", true)
        case "BOOT IOS17": (title, button, destructive) = ("Boot iOS 17 from storage", "Boot", false)
        case "INSTALL IOS17 BOOT PROGRAMS": (title, button, destructive) = ("Install the iOS 17 boot programs", "Install", false)
        case "DELETE STOCK SYSTEM DISK1S1": (title, button, destructive) = ("Delete the stock iOS 15 system", "Delete", true)
        case "CREATE SYSTEM PLACEHOLDER": (title, button, destructive) = ("Create the System placeholder volume", "Create", false)
        case "PATCH BACKBOARDD-PROXIMITY": (title, button, destructive) = ("Install the display fix", "Install", false)
        case "RESTORE BACKBOARDD-PROXIMITY": (title, button, destructive) = ("Restore the original backboardd", "Restore", false)
        case "REPLACE APPLE APPS": (title, button, destructive) = ("Replace Apple's apps with the iOS 16 builds", "Replace", false)
        case "STAGE SYSTEM APPS": (title, button, destructive) = ("Update Apple's apps to iOS 16", "Update", false)
        case "PATCH VIRTUALAUDIO-HAPTICS": (title, button, destructive) = ("Install the haptics fix", "Install", false)
        case "RESTORE VIRTUALAUDIO-HAPTICS": (title, button, destructive) = ("Restore the original audio plug-in", "Restore", false)
        case "ADD HAPTICS ENGINE": (title, button, destructive) = ("Add the haptics engine (experiment)", "Add", false)
        case "REMOVE HAPTICS ENGINE": (title, button, destructive) = ("Remove the haptics engine experiment", "Remove", false)
        case "ACTIVATED", "NO PASSCODE", "NO IMPORTANT DATA", "RESTORE READY", "I ACCEPT", "iPhone8,2", "15.8.8":
            (title, button, destructive) = ("Ready to install?", "All of this is true", false)
        default:
            let destructive = phrase.hasPrefix("DELETE") || phrase.hasPrefix("ERASE") || phrase.hasPrefix("INSTALL")
            (title, button) = (phrase.capitalized, destructive ? "Do it" : "Continue")
            self.destructive = destructive
        }
    }
}
