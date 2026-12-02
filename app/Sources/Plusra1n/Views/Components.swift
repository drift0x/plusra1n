import SwiftUI

enum Theme {
    static let accent = Color(red: 0.25, green: 0.78, blue: 0.95)
    static let good = Color(red: 0.30, green: 0.85, blue: 0.55)
    static let warn = Color(red: 1.0, green: 0.72, blue: 0.25)
    static let bad = Color(red: 1.0, green: 0.38, blue: 0.38)

    static func color(_ status: PortTarget.Status) -> Color {
        switch status {
        case .working: return good
        case .testing: return accent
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

/// The progress bar of a running action: determinate when the engine reports a percentage or stage, otherwise an
/// animated indeterminate bar, with one short status line. It shows only while one of `actions` is the running action
/// and removes itself (with a fade) the moment that action ends, whether it succeeded, failed or was cancelled.
struct ProgressStrip: View {
    @EnvironmentObject var model: AppModel
    let actions: [String]

    init(action: String) { actions = [action] }
    init(actions: [String]) { self.actions = actions }

    var body: some View {
        if let progress = model.activeProgress(for: actions) {
            VStack(alignment: .leading, spacing: 4) {
                Group {
                    if let fraction = progress.fraction {
                        ProgressView(value: fraction)
                            .animation(.easeInOut(duration: 0.3), value: fraction)
                    } else {
                        ProgressView()
                    }
                }
                .progressViewStyle(.linear)
                .tint(Theme.accent)
                HStack(spacing: 8) {
                    Text(progress.statusText)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer(minLength: 0)
                    if let percent = progress.percentText {
                        Text(percent).monospacedDigit()
                    }
                }
                .font(.caption)
                .foregroundStyle(.secondary)
            }
            .padding(.top, 4)
            .transition(.opacity.combined(with: .move(edge: .top)))
        }
    }
}

struct Pill: View {
    let text: String
    let color: Color

    var body: some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .lineLimit(1)
            .fixedSize(horizontal: true, vertical: false)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .foregroundStyle(color)
            .background(color.opacity(0.15), in: Capsule())
    }
}


/// iOS-style stacked notification chrome: the header card sits on top, with peeking
/// card edges underneath while collapsed. Expanding reveals `content` below the header.
struct StackedCards<Header: View, Content: View>: View {
    var expanded: Bool
    var peekCount: Int = 2
    @ViewBuilder var header: Header
    @ViewBuilder var content: Content

    var body: some View {
        VStack(spacing: 0) {
            header
            if expanded { content }
        }
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.quaternary))
        .background(alignment: .top) {
            if !expanded && peekCount > 0 {
                ZStack {
                    ForEach(1...peekCount, id: \.self) { i in
                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                            .fill(.background.secondary)
                            .overlay(
                                RoundedRectangle(cornerRadius: 14, style: .continuous)
                                    .strokeBorder(.quaternary.opacity(0.9))
                            )
                            .offset(y: CGFloat(i) * 7)
                            .scaleEffect(x: 1 - CGFloat(i) * 0.035, y: 1, anchor: .top)
                            .opacity(1 - Double(i) * 0.18)
                    }
                }
                .allowsHitTesting(false)
            }
        }
        .padding(.bottom, expanded || peekCount <= 0 ? 0 : CGFloat(peekCount) * 7)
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
        // PLUSRA1N_SCREENSHOT=1 hides it for screenshots of the preview (development only).
        if model.isMock && ProcessInfo.processInfo.environment["PLUSRA1N_SCREENSHOT"] == nil {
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
