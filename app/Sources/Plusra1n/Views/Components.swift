import SwiftUI

enum Theme {
    static let accent = Color(red: 0.25, green: 0.78, blue: 0.95)
    static let good = Color(red: 0.30, green: 0.85, blue: 0.55)
    static let warn = Color(red: 1.0, green: 0.72, blue: 0.25)
    static let bad = Color(red: 1.0, green: 0.38, blue: 0.38)

    static func color(_ status: PortTarget.Status) -> Color {
        switch status {
        case .working: return good
        case .research: return warn
        case .planned: return .secondary
        }
    }

    static func color(_ tone: LogLine.Tone) -> Color {
        switch tone {
        case .info: return .secondary
        case .success: return good
        case .warning: return warn
        case .error: return bad
        case .trace: return .secondary
        }
    }
}

struct Card<Content: View>: View {
    var padding: CGFloat = 18
    @ViewBuilder var content: Content

    var body: some View {
        content
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.quaternary))
    }
}

struct Pill: View {
    let text: String
    let color: Color

    var body: some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .padding(.horizontal, 8).padding(.vertical, 3)
            .foregroundStyle(color)
            .background(color.opacity(0.15), in: Capsule())
    }
}

struct ScreenHeader: View {
    let title: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.largeTitle.weight(.bold))
            Text(subtitle).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Shown on every screen while the app is driven by MockBackend.
struct PreviewBanner: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        if model.isMock {
            HStack(spacing: 8) {
                Image(systemName: "hammer")
                Text("UI preview — not connected to Plusra1n yet. Nothing touches your iPhone.")
                Spacer()
                Button("Cycle fake device") { model.demoCycleDevice() }
                    .buttonStyle(.borderless)
            }
            .font(.callout)
            .padding(10)
            .background(Theme.warn.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
            .foregroundStyle(Theme.warn)
        }
    }
}

struct Screen<Content: View>: View {
    let title: String
    let subtitle: String
    @ViewBuilder var content: Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                PreviewBanner()
                ScreenHeader(title: title, subtitle: subtitle)
                content
            }
            .padding(28)
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
    }
}
