import SwiftUI
import TetherCore

public struct SetupActions {
    let request: (DrainRequest) -> Void
    let whoopApp: (Bool) -> Void
    let go: (Setup.Step) -> Void
    let stop, finish, privacy: () -> Void
    let fix: (Warning.Fix) -> Void

    public init(
        request: @escaping (DrainRequest) -> Void = { _ in },
        whoopApp: @escaping (Bool) -> Void = { _ in }, go: @escaping (Setup.Step) -> Void = { _ in },
        stop: @escaping () -> Void = {}, finish: @escaping () -> Void = {}, privacy: @escaping () -> Void = {},
        fix: @escaping (Warning.Fix) -> Void = { _ in }
    ) {
        (self.request, self.whoopApp, self.go, self.fix) = (request, whoopApp, go, fix)
        (self.stop, self.finish, self.privacy) = (stop, finish, privacy)
    }
}

/// One thing at a time, in a window that keeps its size.
public struct SetupView: View {
    public static let size = CGSize(width: 480, height: 540)

    let setup: Setup
    let actions: SetupActions
    /// To draw one moment of the animations.
    let moment: Double?
    @State private var older: Bool
    @State private var typed = ""
    @State private var drawn = false
    @Environment(\.accessibilityReduceMotion) private var still

    public init(setup: Setup, actions: SetupActions, older: Bool = false, moment: Double? = nil) {
        self.setup = setup
        self.actions = actions
        self.moment = moment
        _older = State(initialValue: older)
    }

    public var body: some View {
        VStack(spacing: 0) {
            ZStack {
                switch setup.step {
                case .question: question.transition(Self.change)
                case .pair: pair.transition(Self.change)
                case .read: read.transition(Self.change)
                case .finish: finish.transition(Self.change)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .animation(still ? nil : .easeInOut(duration: 0.35), value: setup.step)
            dots
        }
        .padding(.horizontal, 44)
        .padding(.top, 20)
        .padding(.bottom, 20)
        .frame(width: Self.size.width, height: Self.size.height)
    }

    private static let change = AnyTransition.asymmetric(
        insertion: .opacity.combined(with: .offset(x: 24)), removal: .opacity.combined(with: .offset(x: -24)))

    private var dots: some View {
        HStack(spacing: 8) {
            ForEach(Setup.Step.allCases, id: \.self) { step in
                Circle().fill(.primary.opacity(step == setup.step ? 0.7 : 0.15)).frame(width: 6, height: 6)
            }
        }
        .accessibilityElement()
        .accessibilityLabel("Step \(setup.step.rawValue + 1) of \(Setup.Step.allCases.count)")
    }

    // MARK: Steps

    private var question: some View {
        VStack(spacing: 0) {
            Spacer()
            title("Do you still use the WHOOP app?")
            text("Your band can be paired with one device at a time.").padding(.top, 8)
            VStack(spacing: 10) {
                choice(
                    "No, only Tether", "Tether reads the band by itself, about once a day.", chosen: !setup.whoopApp
                ) { actions.whoopApp(false) }
                choice(
                    "Yes, I use both",
                    "Tether reads the band when you ask. Each time, you pair it again in the WHOOP app. "
                        + "WHOOP still gets your data.",
                    chosen: setup.whoopApp
                ) { actions.whoopApp(true) }
            }
            .padding(.top, 26)
            Spacer()
            button("Continue") { actions.go(.pair) }
            HStack(spacing: 5) {
                Text("Your data stays on this Mac.").foregroundStyle(.secondary)
                link("Privacy", action: actions.privacy)
            }
            .font(.system(size: 12))
            .padding(.vertical, 16)
        }
    }

    private var pair: some View {
        VStack(spacing: 0) {
            Spacer()
            BandPicture(showing: picture, moment: moment)
            VStack(spacing: 0) {
                Group {
                    if let pairing = setup.pairing {
                        title(words(pairing).0)
                        text(words(pairing).1).padding(.top, 8)
                    } else {
                        title("Pair your band")
                        text("On your phone, close the WHOOP app and turn Bluetooth off. Put the band on.")
                            .padding(.top, 8)
                        soft(
                            "This unpairs your phone. The band may record nothing for the next 10 to 70 minutes. "
                                + "If its clock is wrong, Tether sets it."
                        )
                        .padding(.top, 10)
                    }
                }
                problem.padding(.top, 14)
            }
            // As high in every state, so that the picture stays where it is.
            .frame(height: 176, alignment: .top)
            .padding(.top, 4)
            Spacer(minLength: 0)
            button(setup.problem == nil ? "Start" : "Try again") { actions.request(.pair) }
                .opacity(setup.pairing == nil ? 1 : 0).disabled(setup.pairing != nil)
            link(setup.pairing == nil ? "Back" : "Stop") {
                if setup.pairing == nil { actions.go(.question) } else { actions.stop() }
            }
            .padding(.vertical, 16)
        }
    }

    private var picture: BandPicture.Showing {
        switch setup.pairing {
        case nil, .permission: .still
        case .looking, .stillLooking, .refused: .tapping
        case .found, .accepting: .connecting
        }
    }

    private func words(_ pairing: Setup.Pairing) -> (String, String) {
        switch pairing {
        case .looking:
            ("Tap the band", "Firmly, again and again, until its light flashes blue. Tether does the rest.")
        case .stillLooking:
            ("Keep tapping", "No band yet. Is Bluetooth off on your phone, and the band near this Mac?")
        case .refused:
            ("Found it. Keep tapping", "The band is here. It pairs once its light flashes blue.")
        case .found: ("Found your band", "Connecting.")
        case .accepting: ("Almost there", "If macOS asks whether to pair, agree.")
        case .permission: ("Allow Bluetooth", "macOS asks whether Tether may use Bluetooth. Tether needs it to reach the band.")
        }
    }

    @ViewBuilder private var read: some View {
        if let reading = setup.reading {
            VStack(spacing: 0) {
                Spacer()
                progress(reading)
                title("Reading your band").padding(.top, 26)
                text("Keep it near this Mac. You can close this window. Tether tells you when your first night is ready.")
                    .padding(.top, 8)
                Spacer()
                link("Stop", action: actions.stop).padding(.vertical, 16)
            }
        } else {
            VStack(spacing: 0) {
                Spacer(minLength: 0)
                BandPicture(showing: .paired, moment: moment).scaleEffect(0.72, anchor: .bottom).frame(height: 104, alignment: .bottom)
                title("Your band is paired")
                text("What should Tether read?").padding(.top, 6)
                VStack(spacing: 10) {
                    choice(
                        "Just what's new", "What the band has not handed over yet. Each day takes about 6 minutes.",
                        chosen: !older
                    ) { older = false }
                    choice(
                        "Everything it has",
                        "About three weeks, also what the WHOOP app has already collected. Recovery then has nights "
                            + "to compare with from the start. Takes up to 2½ hours.",
                        chosen: older
                    ) { older = true }
                }
                .padding(.top, 16)
                if older {
                    HStack(spacing: 8) {
                        soft("This moves the band's sync position back, and returns it afterwards. Type “reread” to agree.")
                        TextField("", text: $typed).textFieldStyle(.roundedBorder).frame(width: 90)
                            .accessibilityLabel("Type reread to agree")
                    }
                    .padding(.top, 10)
                }
                problem.padding(.top, 10)
                Spacer(minLength: 8)
                button("Read the band", enabled: !older || typed.trimmingCharacters(in: .whitespaces) == "reread") {
                    actions.request(older ? .reread(weeks: 3, confirmation: typed) : .now)
                }
                .padding(.bottom, 16)
            }
        }
    }

    @ViewBuilder private var finish: some View {
        VStack(spacing: 0) {
            Spacer()
            if let today = setup.today {
                firstNight(today)
            } else if setup.noNight {
                BandPicture(showing: .paired, moment: moment)
                title("All set")
                text("There is no full night on the band yet. Wear it tonight, and your first night appears tomorrow.")
                    .padding(.top, 8)
            } else {
                progress(nil)
                title("Working out your nights").padding(.top, 26)
                text("Your band has been read. This takes a minute or two.").padding(.top, 8)
            }
            Spacer()
            button("Open Tether", action: actions.finish).opacity(setup.waiting ? 0 : 1).disabled(setup.waiting)
            soft(
                setup.whoopApp
                    ? "To read the band again, click the Tether icon in the menu bar."
                    : "From now on Tether reads the band by itself, about once a day."
            )
            .padding(.vertical, 16)
        }
    }

    private func firstNight(_ today: Today) -> some View {
        let summary = Summary(today, lastDrain: nil, now: Date())
        let sleep = summary.night[0], recovery = summary.night[1]
        return VStack(spacing: 0) {
            soft(summary.title)
            title("Here is your first night").padding(.top, 4)
            HStack(alignment: .top, spacing: 34) {
                ring(sleep, today.fills?.sleep ?? 0, "", delay: 0)
                ring(
                    recovery, today.fills?.recovery ?? 0,
                    today.night.recovery == nil ? "After five more nights" : "", delay: 0.15)
            }
            .padding(.top, 28)
            HStack(spacing: 44) {
                ForEach(summary.night.dropFirst(2)) { row in
                    VStack(spacing: 3) {
                        HStack(alignment: .firstTextBaseline, spacing: 3) {
                            Text(row.value).font(.system(size: 20, weight: .light)).monospacedDigit()
                            Text(row.unit).font(.system(size: 11)).foregroundStyle(.secondary)
                        }
                        caption(row.label)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .padding(.top, 26)
        }
        .onAppear { drawn = true }
    }

    // MARK: Parts

    private func ring(_ row: Summary.Row, _ fill: Double, _ note: String, delay: Double) -> some View {
        VStack(spacing: 10) {
            ZStack {
                // A score of 0 draws no ring, but must not look like missing data.
                Circle().stroke(row.tone == .low ? Palette.colour(.low).opacity(0.3) : .primary.opacity(0.09), lineWidth: 5)
                Circle().trim(from: 0, to: drawn || moment != nil ? fill : 0)
                    .stroke(Palette.colour(row.tone), lineWidth: 5)
                    .rotationEffect(.degrees(-90))
                    .animation(still ? nil : .timingCurve(0.25, 0.8, 0.25, 1, duration: 1.1).delay(0.3 + delay), value: drawn)
                Text(row.value).font(.system(size: 25, weight: .light)).monospacedDigit()
            }
            .frame(width: 124, height: 124)
            caption(row.label)
            if !note.isEmpty { soft(note) }
        }
        .accessibilityElement(children: .combine)
    }

    /// Fills while the band is read, and turns while nothing is known.
    private func progress(_ reading: Setup.Reading?) -> some View {
        ZStack {
            Circle().stroke(.primary.opacity(0.09), lineWidth: 5)
            if let fraction = reading?.fraction {
                Circle().trim(from: 0, to: max(fraction, 0.01))
                    .stroke(BandPicture.blue, style: StrokeStyle(lineWidth: 5, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                    .animation(.linear(duration: 2), value: fraction)
            } else if still {
                EmptyView()
            } else {
                TimelineView(.animation(paused: moment != nil)) { timeline in
                    let time = moment ?? timeline.date.timeIntervalSinceReferenceDate
                    Circle().trim(from: 0, to: 0.2)
                        .stroke(BandPicture.blue, style: StrokeStyle(lineWidth: 5, lineCap: .round))
                        .rotationEffect(.degrees(time.truncatingRemainder(dividingBy: 1.6) / 1.6 * 360))
                }
            }
            if let minutes = reading?.minutesLeft {
                VStack(spacing: 2) {
                    soft("about")
                    Text(minutes < 60 ? "\(minutes) min" : "\(minutes / 60) h \(String(format: "%02d", minutes % 60))")
                        .font(.system(size: 27, weight: .light)).monospacedDigit()
                    soft("left")
                }
            }
        }
        .frame(width: 156, height: 156)
        .accessibilityElement(children: .combine)
    }

    private func choice(_ name: String, _ detail: String, chosen: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Image(systemName: chosen ? "largecircle.fill.circle" : "circle")
                    .font(.system(size: 14)).foregroundStyle(chosen ? .primary : .secondary)
                VStack(alignment: .leading, spacing: 3) {
                    Text(name).font(.system(size: 14))
                    Text(detail).font(.system(size: 12)).foregroundStyle(.secondary).lineSpacing(1)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 14).padding(.vertical, 11)
            .background(
                RoundedRectangle(cornerRadius: 10, style: .continuous).fill(.primary.opacity(chosen ? 0.05 : 0)))
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .strokeBorder(.primary.opacity(chosen ? 0.45 : 0.13)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    @ViewBuilder private var problem: some View {
        if let problem = setup.problem {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Circle().fill(Palette.warn).frame(width: 6, height: 6)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] + 2 }
                VStack(alignment: .leading, spacing: 4) {
                    Text(problem.text).font(.system(size: 13)).fixedSize(horizontal: false, vertical: true)
                    if let fix = problem.fix { link(name(of: fix)) { actions.fix(fix) } }
                }
            }
        }
    }

    private func name(of fix: Warning.Fix) -> String {
        switch fix {
        case .openPrivacySettings, .openBluetoothSettings: "Open Settings"
        case .readMore: "Read more"
        default: "Try again"
        }
    }

    private func title(_ words: String) -> some View {
        Text(words).font(.system(size: 23, weight: .light)).multilineTextAlignment(.center)
            .accessibilityAddTraits(.isHeader)
    }

    private func text(_ words: String) -> some View {
        Text(words).font(.system(size: 13)).lineSpacing(2).multilineTextAlignment(.center)
            .frame(maxWidth: 340).fixedSize(horizontal: false, vertical: true)
    }

    private func soft(_ words: String) -> some View {
        Text(words).font(.system(size: 12)).lineSpacing(2).foregroundStyle(.secondary)
            .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
    }

    private func caption(_ words: String) -> some View {
        Text(words.uppercased()).font(.system(size: 10)).tracking(1.8).foregroundStyle(.secondary)
    }

    private func link(_ words: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(words).underline() }.buttonStyle(.plain).font(.system(size: 12))
    }

    private func button(_ words: String, enabled: Bool = true, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(words).frame(minWidth: 130) }.buttonStyle(Pill()).disabled(!enabled)
            .keyboardShortcut(.defaultAction)
    }
}

/// Like the day and range buttons of the web pages.
private struct Pill: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 14))
            .padding(.horizontal, 20).padding(.vertical, 8)
            .foregroundStyle(Color(nsColor: .windowBackgroundColor))
            .background(Capsule().fill(.primary))
            .opacity(!enabled ? 0.3 : configuration.isPressed ? 0.7 : 1)
    }
}
