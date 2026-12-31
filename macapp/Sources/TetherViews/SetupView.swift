import SwiftUI
import TetherCore

public struct SetupActions {
    let request: (DrainRequest) -> Void
    let whoopApp: (Bool) -> Void
    let stop, finish, privacy: () -> Void
    let fix: (Warning.Fix) -> Void

    public init(
        request: @escaping (DrainRequest) -> Void = { _ in },
        whoopApp: @escaping (Bool) -> Void = { _ in }, stop: @escaping () -> Void = {},
        finish: @escaping () -> Void = {}, privacy: @escaping () -> Void = {},
        fix: @escaping (Warning.Fix) -> Void = { _ in }
    ) {
        (self.request, self.whoopApp, self.fix) = (request, whoopApp, fix)
        (self.stop, self.finish, self.privacy) = (stop, finish, privacy)
    }
}

public struct SetupView: View {
    let setup: Setup
    let actions: SetupActions
    @State private var weeks: Int
    @State private var typed = ""

    public init(setup: Setup, actions: SetupActions, weeks: Int = 0) {
        self.setup = setup
        self.actions = actions
        _weeks = State(initialValue: weeks)
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            switch setup.step {
            case .pair: pair
            case .read: read
            case .done: done
            }
        }
        .padding(.horizontal, 36)
        .padding(.top, 28)
        .padding(.bottom, 26)
        .frame(width: 460, alignment: .leading)
    }

    @ViewBuilder private var pair: some View {
        heading("Step 1 of 2", "Pair your band")
        VStack(alignment: .leading, spacing: 10) {
            point(1, "On your phone, close the WHOOP app and turn Bluetooth off.")
            point(2, "Tap the band firmly, again and again, until its light flashes blue.")
            point(3, "Press Pair straight away. If macOS asks, allow Bluetooth and accept the pairing.")
        }
        soft("The band can be paired with one device, so this unpairs your phone. "
            + "It may record nothing for the next 10 to 70 minutes. Tether also corrects the band's clock if it is wrong.")
            .padding(.top, 16)
        Toggle(isOn: Binding(get: { setup.whoopApp }, set: actions.whoopApp)) {
            Text("I still use the WHOOP app with this band").font(.system(size: 13))
        }
        .toggleStyle(Tick())
        .disabled(setup.busy != nil)
        .padding(.top, 16)
        if setup.whoopApp {
            soft("Then Tether reads the band only when you ask. Each time, you will need to pair the band "
                + "again in the WHOOP app. Tether puts the band's sync position back, so WHOOP still gets "
                + "your data.")
                .padding(.top, 6)
        }
        end("Pair") { actions.request(.clock) }
    }

    @ViewBuilder private var read: some View {
        heading("Step 2 of 2", "Read it for the first time")
        text("The band is paired. Tether now reads what the band has stored and not handed over yet. "
            + "Each day of it takes about 6 minutes, and the band holds about three weeks.")
        soft("Keep the band near this Mac. You can close this window.").padding(.top, 10)
        if setup.busy == nil {
            HStack {
                Text("Older nights too").font(.system(size: 13))
                Spacer()
                ForEach([0, 1, 2, 3], id: \.self) { choice in
                    Button { weeks = choice } label: {
                        Text(choice == 0 ? "None" : choice == 1 ? "1 week" : "\(choice) weeks")
                            .font(.system(size: 12))
                            .underline(choice == weeks)
                            .foregroundStyle(choice == weeks ? .primary : .secondary)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.top, 18)
            if weeks > 0 {
                soft("For nights the WHOOP app has already collected. They are still on the band. Without them, "
                    + "Recovery first appears after six nights. This moves the band's sync position back, reads "
                    + "from there, and puts it back. It takes \(Setup.duration(weeks: weeks)).")
                    .padding(.top, 6)
                HStack {
                    Text("Type “reread” to go ahead").font(.system(size: 13))
                    TextField("", text: $typed).textFieldStyle(.roundedBorder).frame(width: 110)
                }
                .padding(.top, 10)
            }
        }
        end("Read the band", enabled: weeks == 0 || typed.trimmingCharacters(in: .whitespaces) == "reread") {
            actions.request(weeks == 0 ? .now : .reread(weeks: weeks, confirmation: typed))
        }
    }

    @ViewBuilder private var done: some View {
        heading("Done", "Your band has been read")
        text("Your nights appear within about five minutes. Recovery needs five earlier nights, and Strain "
            + "for a day appears after the next night.")
        soft(setup.whoopApp
            ? "Press Read the band now, under the menu-bar icon, whenever you want newer data."
            : "From now on Tether reads the band by itself, about once a day, when it is near this Mac.")
            .padding(.top, 10)
        end("Open Tether", action: actions.finish)
    }

    // MARK: Parts

    private func heading(_ small: String, _ large: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(small.uppercased()).font(.system(size: 10)).tracking(1.8).foregroundStyle(.secondary)
            Text(large).font(.system(size: 22, weight: .light)).accessibilityAddTraits(.isHeader)
        }
        .padding(.bottom, 18)
    }

    private func point(_ number: Int, _ words: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text("\(number)").font(.system(size: 13)).monospacedDigit().foregroundStyle(.secondary)
            text(words)
        }
    }

    private func text(_ words: String) -> some View {
        Text(words).font(.system(size: 13)).lineSpacing(2).fixedSize(horizontal: false, vertical: true)
    }

    private func soft(_ words: String) -> some View {
        Text(words).font(.system(size: 12)).lineSpacing(2).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    /// The bottom of a step: what went wrong, what is going on, and the one button.
    @ViewBuilder private func end(_ label: String, enabled: Bool = true, action: @escaping () -> Void) -> some View {
        if let problem = setup.problem {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Circle().fill(Palette.warn).frame(width: 6, height: 6)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] + 2 }
                VStack(alignment: .leading, spacing: 4) {
                    text(problem.text)
                    if let fix = problem.fix {
                        Button { actions.fix(fix) } label: { Text(fixLabel(fix)).underline() }
                            .buttonStyle(.plain).font(.system(size: 12))
                    }
                }
            }
            .padding(.top, 18)
        }
        Divider().padding(.top, 20)
        HStack {
            if let busy = setup.busy {
                Text(busy).font(.system(size: 13)).foregroundStyle(.secondary)
                Spacer()
                Button(action: actions.stop) { Text("Stop").underline() }
                    .buttonStyle(.plain).font(.system(size: 13))
            } else {
                if setup.step == .pair {
                    Text("Your data stays on this Mac.").foregroundStyle(.secondary)
                    Button(action: actions.privacy) { Text("Privacy").underline() }.buttonStyle(.plain)
                }
                Spacer()
                Button(action: action) { Text(label) }.buttonStyle(Pill()).disabled(!enabled)
                    .keyboardShortcut(.defaultAction)
            }
        }
        .font(.system(size: 12))
        .frame(height: 30)
        .padding(.top, 14)
    }

    private func fixLabel(_ fix: Warning.Fix) -> String {
        switch fix {
        case .openPrivacySettings, .openBluetoothSettings: "Open Settings"
        case .readMore: "Read more"
        default: "Try again"
        }
    }
}

/// Like the day and range buttons of the web pages.
private struct Pill: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13))
            .padding(.horizontal, 18).padding(.vertical, 6)
            .foregroundStyle(Color(nsColor: .windowBackgroundColor))
            .background(Capsule().fill(.primary))
            .opacity(!enabled ? 0.3 : configuration.isPressed ? 0.7 : 1)
    }
}

private struct Tick: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            HStack(spacing: 8) {
                Image(systemName: configuration.isOn ? "checkmark.square.fill" : "square").font(.system(size: 14))
                configuration.label
            }
        }
        .buttonStyle(.plain)
    }
}
