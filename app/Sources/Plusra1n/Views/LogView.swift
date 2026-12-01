import AppKit
import SwiftUI

struct LogView: View {
    @EnvironmentObject var model: AppModel

    private static let time: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss"
        return formatter
    }()

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Log").font(.title2.weight(.bold))
                Spacer()
                Button("Copy all") {
                    let text = model.log.map { "\(Self.time.string(from: $0.date))  \($0.text)" }.joined(separator: "\n")
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(text, forType: .string)
                }
                Button("Clear") { model.log.removeAll() }
            }
            .padding(16)
            Divider()
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 3) {
                        if model.log.isEmpty {
                            Text("Nothing yet. Commands and output show up here.").foregroundStyle(.secondary)
                        }
                        ForEach(model.log) { line in
                            HStack(alignment: .top, spacing: 10) {
                                Text(Self.time.string(from: line.date)).foregroundStyle(.tertiary)
                                Text(line.text).foregroundStyle(Theme.color(line.tone)).textSelection(.enabled)
                            }
                            .font(.callout.monospaced())
                            .id(line.id)
                        }
                    }
                    .padding(16)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .onChange(of: model.log.count) { _, _ in
                    if let last = model.log.last { proxy.scrollTo(last.id, anchor: .bottom) }
                }
            }
        }
    }
}
