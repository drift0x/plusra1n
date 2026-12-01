import AppKit
import SwiftUI

/// iPhone 6s Plus DFU timing comes from DFUTiming (Models.swift).
struct DFUGuideView: View {
    @EnvironmentObject var model: AppModel

    struct Phase: Identifiable {
        let id: Int
        let title: String
        let instruction: String
        let seconds: Int
        let buttons: Set<PhoneButton>
    }

    enum PhoneButton { case side, home }

    /// Locked in when Start is pressed: the phone drops off USB while the buttons are held, so the live state
    /// can't be trusted mid-countdown.
    @State private var locked: DFUTiming?
    @State private var override: DFUTiming?          // the user's one-click correction, if the guess was wrong
    var timing: DFUTiming { locked ?? override ?? model.dfuTiming }

    var phases: [Phase] {
        [
            Phase(id: 0, title: "Get ready", instruction: "Plug the iPhone in. Rest your fingers on Side and Home.", seconds: DFUTiming.getReady, buttons: []),
            Phase(id: 1, title: "Hold both", instruction: "Hold Side + Home together. Keep holding when the screen goes black.", seconds: timing.holdBoth, buttons: [.side, .home]),
            Phase(id: 2, title: "Release Side", instruction: "Let go of Side. Keep holding Home.", seconds: timing.holdHome, buttons: [.home]),
            Phase(id: 3, title: "Let go", instruction: "Release everything. The screen should stay black.", seconds: 0, buttons: []),
        ]
    }

    @State private var phaseIndex: Int?
    @State private var remaining = 0
    @State private var timer: Timer?

    var current: Phase? { phaseIndex.map { phases[$0] } }

    var body: some View {
        Screen(title: "DFU guide", subtitle: "Follow along. It stops by itself once the Mac sees DFU.") {
            Card {
                HStack(alignment: .center, spacing: 36) {
                    PhoneDiagram(pressed: current?.buttons ?? [])
                    VStack(alignment: .leading, spacing: 16) {
                        if model.device.isReady {
                            Label("DFU detected", systemImage: "checkmark.circle.fill")
                                .font(.title.weight(.bold)).foregroundStyle(Theme.good)
                            Text("You're in. Head back to Boot.").foregroundStyle(.secondary)
                        } else if let phase = current {
                            Text(phase.title).font(.title.weight(.bold))
                            Text(phase.instruction).font(.title3).foregroundStyle(.secondary)
                            if phase.seconds > 0 {
                                CountdownRing(remaining: remaining, total: phase.seconds)
                            }
                        } else {
                            Text("Ready when you are").font(.title.weight(.bold))
                            Text("Takes about \(timing.total) seconds. The screen stays black in DFU mode, and the guide stops by itself once the Mac sees it.")
                                .foregroundStyle(.secondary)
                            if phaseIndex == nil {
                                HStack(spacing: 6) {
                                    Image(systemName: "timer").foregroundStyle(.secondary)
                                    Text(timing.isRecovery ? "Timing for a phone in Recovery or frozen" : "Timing for a phone in normal iOS")
                                        .foregroundStyle(.secondary)
                                    Button(timing.isRecovery ? "It's in normal iOS" : "It's in Recovery or frozen") {
                                        override = timing.isRecovery ? .fromNormal : .fromRecovery
                                    }
                                    .buttonStyle(.link)
                                }
                                .font(.callout)
                            }
                        }
                        if !model.device.isReady {          // nothing to start once DFU is detected
                            HStack {
                                Button(phaseIndex == nil ? "Start" : "Restart", action: start)
                                    .buttonStyle(.borderedProminent).tint(Theme.accent).controlSize(.large)
                                if phaseIndex != nil { Button("Cancel", action: stop).controlSize(.large) }
                            }
                        }
                    }
                    Spacer(minLength: 0)
                }
            }

            Card {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(phases.dropFirst()) { phase in
                        HStack(spacing: 12) {
                            Image(systemName: icon(for: phase))
                                .foregroundStyle(phase.id == phaseIndex ? Theme.accent : .secondary)
                                .frame(width: 20)
                            VStack(alignment: .leading) {
                                Text(phase.title).fontWeight(.semibold)
                                Text(phase.instruction).font(.callout).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if phase.seconds > 0 { Text("\(phase.seconds)s").monospacedDigit().foregroundStyle(.secondary) }
                        }
                    }
                }
            }
        }
        .onChange(of: model.device) { _, state in if state.isReady { stop() } }
        .onDisappear(perform: stop)
    }

    func icon(for phase: Phase) -> String {
        guard let index = phaseIndex else { return "circle" }
        if phase.id < index { return "checkmark.circle.fill" }
        return phase.id == index ? "circle.inset.filled" : "circle"
    }

    func start() {
        stop()
        locked = override ?? model.dfuTiming
        enter(0)
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { _ in
            Task { @MainActor in tick() }
        }
    }

    func enter(_ index: Int) {
        phaseIndex = index
        remaining = phases[index].seconds
        if phases[index].seconds > 0 { NSSound(named: "Tink")?.play() }
    }

    func tick() {
        guard let index = phaseIndex else { return }
        remaining -= 1
        if remaining <= 0 {
            if index + 1 < phases.count {
                enter(index + 1)
                if phases[index + 1].seconds == 0 { timer?.invalidate(); timer = nil }
            }
        }
    }

    func stop() {
        timer?.invalidate()
        timer = nil
        if !model.device.isReady { phaseIndex = nil; locked = nil }
    }
}

struct CountdownRing: View {
    let remaining: Int
    let total: Int

    var body: some View {
        ZStack {
            Circle().stroke(.quaternary, lineWidth: 8)
            Circle()
                .trim(from: 0, to: CGFloat(max(remaining, 0)) / CGFloat(max(total, 1)))
                .stroke(Theme.accent, style: StrokeStyle(lineWidth: 8, lineCap: .round))
                .rotationEffect(.degrees(-90))
                .animation(.linear(duration: 1), value: remaining)
            Text("\(max(remaining, 0))").font(.system(size: 34, weight: .bold, design: .rounded)).monospacedDigit()
        }
        .frame(width: 96, height: 96)
    }
}

/// Simple iPhone 6s Plus outline with the two DFU buttons lit when they should be held.
struct PhoneDiagram: View {
    let pressed: Set<DFUGuideView.PhoneButton>

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 26).strokeBorder(.secondary, lineWidth: 3)
                .frame(width: 120, height: 240)
            RoundedRectangle(cornerRadius: 4).fill(.black.opacity(0.85))
                .frame(width: 100, height: 176)
            // Home button
            Circle()
                .fill(pressed.contains(.home) ? Theme.accent.opacity(0.35) : Color.clear)
                .overlay(Circle().strokeBorder(pressed.contains(.home) ? Theme.accent : Color.secondary, lineWidth: 2))
                .shadow(color: pressed.contains(.home) ? Theme.accent.opacity(0.8) : .clear, radius: 6)
                .frame(width: 24, height: 24).offset(y: 102)
            // Volume buttons and mute switch (never pressed), for orientation
            RoundedRectangle(cornerRadius: 3).fill(.secondary.opacity(0.4)).frame(width: 6, height: 30).offset(x: -63, y: -36)
            RoundedRectangle(cornerRadius: 3).fill(.secondary.opacity(0.4)).frame(width: 6, height: 30).offset(x: -63, y: -72)
            RoundedRectangle(cornerRadius: 3).fill(.secondary.opacity(0.4)).frame(width: 6, height: 14).offset(x: -63, y: -100)
            // Side button: right edge
            button(lit: pressed.contains(.side)).frame(width: 6, height: 36).offset(x: 63, y: -66)
        }
        .frame(width: 150, height: 250)
        .animation(.easeInOut(duration: 0.2), value: pressed)
    }

    func button(lit: Bool) -> some View {
        RoundedRectangle(cornerRadius: 3)
            .fill(lit ? Theme.accent : Color.secondary.opacity(0.4))
            .shadow(color: lit ? Theme.accent.opacity(0.8) : .clear, radius: 6)
    }
}
