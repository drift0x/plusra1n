import SwiftUI

struct ExtrasView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        Screen(title: "Extras", subtitle: "Optional add-ons. Off by default, backed up on install, fully removable.") {
            ForEach(model.extras) { extra in
                Card {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 16) {
                            Image(systemName: extra.symbol)
                                .font(.title2)
                                .foregroundStyle(extra.available ? Theme.accent : .secondary)
                                .frame(width: 44, height: 44)
                                .background((extra.available ? Theme.accent : Color.secondary).opacity(0.12),
                                            in: RoundedRectangle(cornerRadius: 10))
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 8) {
                                    Text(extra.title).font(.headline)
                                    if !extra.available { Pill(text: "Coming soon", color: .secondary) }
                                    if ["home-button", "jailbreak", "hactivate"].contains(extra.id) { Pill(text: "Modifies system files", color: Theme.warn) }
                                }
                                Text(extra.detail).font(.callout).foregroundStyle(.secondary)
                                if !extra.choices.isEmpty && extra.available {
                                    Picker(extra.choiceLabel, selection: Binding(get: { extra.choice ?? extra.choices[0] },
                                                                                 set: { model.setChoice(extra, $0) })) {
                                        ForEach(extra.choices, id: \.self) { Text($0).tag($0) }
                                    }
                                    .pickerStyle(.menu)
                                    .fixedSize()
                                    .disabled(extra.enabled || model.busy)
                                    .help(extra.enabled ? "Installed. Pick before enabling." : "Choose before turning it on")
                                    .padding(.top, 4)
                                }
                            }
                            Spacer()
                            if extra.available {
                                Toggle("", isOn: Binding(get: { extra.enabled }, set: { _ in model.toggle(extra) }))
                                    .toggleStyle(.switch)
                                    .labelsHidden()
                                    .disabled(model.busy)
                            }
                        }
                        ProgressStrip(action: "extra:\(extra.id)")
                    }
                }
                .opacity(extra.available ? 1 : 0.6)
            }
        }
    }
}
