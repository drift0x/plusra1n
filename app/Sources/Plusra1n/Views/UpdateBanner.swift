import SwiftUI

/// The update strip at the top of the window: an "Update now" card when a newer release exists, live progress while it
/// downloads and installs, and a short note after a manual check. Invisible otherwise.
struct UpdateBanner: View {
    @EnvironmentObject var model: AppModel
    @ObservedObject var updater: Updater

    var body: some View {
        Group {
            if let release = updater.available {
                card(release)
            } else if let message = updater.message {
                note(message)
            }
        }
        .padding(.horizontal, 24)
        .padding(.top, updater.available != nil || updater.message != nil ? 12 : 0)
        .animation(.easeInOut(duration: 0.25), value: updater.available)
        .animation(.easeInOut(duration: 0.25), value: updater.message)
        .animation(.easeInOut(duration: 0.25), value: updater.phase)
    }

    private func card(_ release: ReleaseInfo) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 12) {
                    Image(systemName: "arrow.down.circle.fill").font(.title2).foregroundStyle(Theme.accent)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(release.experimental ? "Experimental update available" : "Update available").fontWeight(.semibold)
                            Pill(text: release.tag, color: Theme.accent)
                            if release.experimental {
                                Pill(text: "experimental", color: Theme.warn)
                            } else if release.prerelease {
                                Pill(text: "pre-release", color: Theme.warn)
                            }
                        }
                        Text(subtitle(release)).font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 8)
                    if let url = release.pageURL, !updater.isWorking {
                        Link("Release notes", destination: url).font(.callout)
                    }
                    if updater.phase == .downloading {
                        Button("Cancel") { updater.cancelDownload() }
                    }
                    Button { updater.updateNow() } label: {
                        Label("Update now", systemImage: "arrow.down.to.line")
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(Theme.accent)
                    .disabled(updater.phase != .idle)
                }
                if updater.isWorking {
                    VStack(alignment: .leading, spacing: 4) {
                        if let fraction = updater.fraction {
                            ProgressView(value: fraction).progressViewStyle(.linear).tint(Theme.accent)
                        } else {
                            ProgressView().progressViewStyle(.linear).tint(Theme.accent)
                        }
                        Text(updater.status).font(.caption).foregroundStyle(.secondary)
                    }
                    .transition(.opacity)
                }
                if let message = updater.message {
                    HStack(spacing: 6) {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.warn)
                        Text(message).font(.callout)
                        Spacer()
                        Button("OK") { updater.message = nil }.buttonStyle(.borderless)
                    }
                }
            }
        }
    }

    private func subtitle(_ release: ReleaseInfo) -> String {
        let installed = "You have \(Updater.currentVersion)"
        if release.experimental {
            return "\(installed), the newest normal build. \(release.tag) is an unproven test build; it may not boot. Installing asks first."
        }
        if Updater.compareVersions(release.version, Updater.currentVersion) == 0 {
            return "\(installed); the \(release.tag) download was updated \(release.asset.updatedAt.formatted(date: .abbreviated, time: .shortened))."
        }
        return "\(installed). \(release.name) is ready to install; the app restarts to finish."
    }

    private func note(_ message: String) -> some View {
        Card(padding: 12) {
            HStack(spacing: 8) {
                Image(systemName: "info.circle.fill").foregroundStyle(Theme.accent)
                Text(message).font(.callout)
                Spacer()
                Button("OK") { updater.message = nil }.buttonStyle(.borderless)
            }
        }
    }
}

/// Sidebar footer line: current version and a "Check for updates" button.
struct UpdateCheckButton: View {
    @ObservedObject var updater: Updater

    var body: some View {
        HStack(spacing: 6) {
            if updater.phase == .checking {
                ProgressView().controlSize(.small)
                Text("Checking…")
            } else {
                Button { Task { await updater.check() } } label: {
                    Label(updater.available == nil ? "Check for updates" : "Update available", systemImage: "arrow.triangle.2.circlepath")
                }
                .buttonStyle(.link)
                .disabled(updater.isWorking)
            }
            Spacer(minLength: 0)
            Text("v\(Updater.currentVersion)").foregroundStyle(.secondary)
        }
        .font(.caption)
    }
}
