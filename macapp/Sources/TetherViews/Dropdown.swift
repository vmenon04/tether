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
    let open, dashboards, retry, quit: () -> Void

    public init(
        open: @escaping () -> Void = {}, dashboards: @escaping () -> Void = {},
        retry: @escaping () -> Void = {}, quit: @escaping () -> Void = {}
    ) {
        (self.open, self.dashboards, self.retry, self.quit) = (open, dashboards, retry, quit)
    }
}

public struct Dropdown: View {
    let status: Status
    let actions: Actions

    public init(status: Status, actions: Actions) {
        self.status = status
        self.actions = actions
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            content
            Divider().padding(.top, 14)
            footer.padding(.top, 10)
        }
        .padding(.horizontal, 18)
        .padding(.top, 16)
        .padding(.bottom, 12)
        .frame(width: 280)
    }

    @ViewBuilder private var content: some View {
        switch status {
        case .loading: message("Loading…")
        case .ready(let summary): numbers(summary)
        case .notInstalled: message("Tether's server isn't installed on this Mac.")
        case .appTooOld: message("The server is newer than this app. Quit Tether and open it again.")
        case .down:
            message("Tether's server isn't answering. It may still be starting.")
            Button(action: actions.retry) { Text("Try again").underline() }
                .buttonStyle(.plain)
                .font(.system(size: 12))
                .padding(.top, 8)
        }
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
