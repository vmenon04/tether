import SwiftUI
import TetherCore

/// The colours of the Today page (src/tether/api/static/tether.css).
enum Palette {
    static func colour(_ tone: Today.Tone) -> Color {
        switch tone {
        case .good: Color(red: 0.298, green: 0.686, blue: 0.420)
        case .fair: warn
        case .low: Color(red: 0.878, green: 0.322, blue: 0.322)
        case .none: .clear
        }
    }
    static let warn = Color(red: 0.831, green: 0.627, blue: 0.090)
}

public struct Actions {
    let open, dashboards, retry, quit, readBand, setUp, stopReading, backUp, showWords: () -> Void
    let fix: (Warning.Fix) -> Void

    public init(
        open: @escaping () -> Void = {}, dashboards: @escaping () -> Void = {},
        retry: @escaping () -> Void = {}, quit: @escaping () -> Void = {},
        readBand: @escaping () -> Void = {}, setUp: @escaping () -> Void = {},
        stopReading: @escaping () -> Void = {}, backUp: @escaping () -> Void = {},
        showWords: @escaping () -> Void = {},
        fix: @escaping (Warning.Fix) -> Void = { _ in }
    ) {
        (self.readBand, self.setUp, self.stopReading, self.fix) = (readBand, setUp, stopReading, fix)
        (self.backUp, self.showWords) = (backUp, showWords)
        (self.open, self.dashboards, self.retry, self.quit) = (open, dashboards, retry, quit)
    }
}

/// Everything the dropdown shows.
public struct Screen: Equatable, Sendable {
    public var status = Status.loading
    public var warnings: [Warning] = []
    /// What a running drain is doing, or nil.
    public var reading: String?
    /// How the last request ended, if that needs saying.
    public var note: String?
    /// Until then the dropdown offers the setup.
    public var everRead = true
    public var backup = Backup.unknown
    /// The recovery words were never saved outside this Mac, and today is a day to say so.
    public var remindWords = false

    public enum Backup: Equatable, Sendable {
        case unknown, off
        case on(String)
    }

    public init() {}
}

public struct Dropdown: View {
    let screen: Screen
    let actions: Actions

    public init(screen: Screen, actions: Actions) {
        self.screen = screen
        self.actions = actions
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if !screen.warnings.isEmpty { warnings }
            content
            if screen.status != .notInstalled { band.padding(.top, 10) }
            backup
            Divider().padding(.top, 14)
            footer.padding(.top, 10)
        }
        .padding(.horizontal, 18)
        .padding(.top, 16)
        .padding(.bottom, 12)
        .frame(width: 280)
    }

    @ViewBuilder private var content: some View {
        switch screen.status {
        case .loading: message("Loading…")
        case .ready(let summary, _): numbers(summary)
        case .notInstalled: message("Tether's server isn't installed on this Mac.")
        case .appTooOld: message("The server is newer than this app. Quit Tether and open it again.")
        case .down where screen.warnings.contains(.serverDown): EmptyView()
        case .down:
            message("Tether's server isn't answering. It may still be starting.")
            link("Try again", action: actions.retry).padding(.top, 8)
        }
    }

    private var warnings: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(screen.warnings, id: \.kind) { warning in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Circle().fill(Palette.warn).frame(width: 6, height: 6)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] + 2 }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(warning.text())
                            .font(.system(size: 13))
                            .fixedSize(horizontal: false, vertical: true)
                        if let fix = warning.fix, screen.reading == nil || !fix.action.usesBand {
                            link(fix.label) { actions.fix(fix.action) }
                        }
                    }
                }
            }
            Divider().padding(.bottom, 4)
        }
        .padding(.bottom, 6)
    }

    /// Reading the band: the button, or how far it has got, or how it ended.
    @ViewBuilder private var band: some View {
        if let reading = screen.reading {
            HStack(spacing: 6) {
                Text(reading).foregroundStyle(.secondary)
                Spacer()
                link("Stop", action: actions.stopReading)
            }
            .font(.system(size: 12))
        } else {
            VStack(alignment: .leading, spacing: 6) {
                if let note = screen.note {
                    Text(note).font(.system(size: 12)).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                // Another drain would lose the position that still has to be put back.
                if !screen.warnings.contains(.restoreFailed) {
                    if screen.everRead {
                        HStack {
                            link("Read the band now", action: actions.readBand)
                            Spacer()
                            link("Set up again", action: actions.setUp).foregroundStyle(.secondary)
                        }
                    } else {
                        link("Set up your band", action: actions.setUp)
                    }
                }
            }
        }
    }

    @ViewBuilder private var backup: some View {
        switch screen.backup {
        case .off where screen.everRead:
            link("Back up your nights", action: actions.backUp).padding(.top, 8)
        case .on(let words):
            VStack(alignment: .leading, spacing: 6) {
                if screen.remindWords {
                    Text("Your recovery words are only on this Mac. If you lose it, the backup can't be opened.")
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Text(words).foregroundStyle(.secondary)
                    Spacer()
                    link("Recovery words", action: actions.showWords)
                        .foregroundStyle(screen.remindWords ? .primary : .secondary)
                }
            }
            .font(.system(size: 12))
            .padding(.top, 8)
        default: EmptyView()
        }
    }

    private func link(_ text: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(text).underline() }.buttonStyle(.plain).font(.system(size: 12))
    }

    @ViewBuilder private func numbers(_ summary: Summary) -> some View {
        heading(summary.title)
        if let empty = summary.empty {
            message(empty).padding(.top, 8)
        } else {
            rows(summary.night).padding(.top, 4)
            Divider().padding(.vertical, 6)
            rows(summary.activity)
        }
        HStack(spacing: 6) {
            Text(summary.freshness)
            Spacer()
            if let battery = summary.battery { Text("Battery \(battery)") }
        }
        .font(.system(size: 11))
        .foregroundStyle(summary.stale ? AnyShapeStyle(Palette.warn) : AnyShapeStyle(.secondary))
        .padding(.top, 12)
    }

    private func heading(_ text: String) -> some View {
        Text(text.uppercased())
            .font(.system(size: 10))
            .tracking(1.8)
            .foregroundStyle(.secondary)
            .accessibilityAddTraits(.isHeader)
    }

    private func message(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 13))
            .foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func rows(_ rows: [Summary.Row]) -> some View {
        VStack(spacing: 0) {
            ForEach(rows) { row in
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Text(row.label).font(.system(size: 13)).foregroundStyle(.secondary)
                    Spacer()
                    if row.tone != .none {
                        Circle().fill(Palette.colour(row.tone)).frame(width: 6, height: 6)
                            .alignmentGuide(.firstTextBaseline) { $0[.bottom] + 2 }
                            .padding(.trailing, 3)
                            .accessibilityLabel(row.tone.rawValue)
                    }
                    Text(row.value).font(.system(size: 15)).monospacedDigit()
                    if !row.unit.isEmpty {
                        Text(row.unit).font(.system(size: 11)).foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 5)
                .accessibilityElement(children: .combine)
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 16) {
            Button("Open Tether", action: actions.open)
            Button("Dashboards", action: actions.dashboards)
            Spacer()
            Button("Quit", action: actions.quit)
        }
        .buttonStyle(.plain)
        .font(.system(size: 12))
    }
}
