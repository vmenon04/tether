import Foundation

/// What the dropdown says. It words the server's numbers and judges none of them: tones and
/// `stale` come from the server too.
public struct Summary: Equatable, Sendable {
    public struct Row: Equatable, Sendable, Identifiable {
        public let label: String
        public let value: String  // "–" when there is no number
        public let unit: String
        public let tone: Today.Tone
        public var id: String { label }
    }

    public let title: String
    public let night: [Row]
    public let activity: [Row]
    /// Why there are no numbers yet, instead of the rows.
    public let empty: String?
    public let battery: String?
    public let freshness: String
    public let stale: Bool

    public init(_ data: Today, lastDrain: Date?, now: Date, calendar: Calendar = .current) {
        let night = data.night
        if data.isToday || data.day == nil {
            title = "Last night"
        } else {
            title = "Night to \(Self.date(data.day ?? ""))"
        }
        empty = data.day == nil ? "No night yet. The first appears once the band has been read." : nil
        self.night = [
            Row("Sleep", night.asleepHours.map(Self.hours), "", data.tones.sleep),
            Row("Recovery", Self.whole(night.recovery), "", data.tones.recovery),
            Row("HRV", Self.whole(night.hrvMs), "ms"),
            Row("Resting HR", Self.whole(night.restingHrBpm), "bpm"),
        ]
        activity = [
            Row(data.isToday ? "Strain yesterday" : "Strain, day before", Self.whole(data.yesterday.strain), ""),
            Row(data.isToday ? "Active today" : "Active that day", Self.whole(data.today.activeMinutes), "min"),
        ]
        battery = data.band.batteryPercent.map { "\($0)%" }
        stale = data.band.stale
        if let newest = data.band.newestDataAt, data.band.stale {
            freshness = "Newest data \(Self.ago(newest, now))"
        } else if let drain = lastDrain ?? data.band.newestDataAt {
            freshness = "\(lastDrain == nil ? "Newest data" : "Band read") \(Self.ago(drain, now))"
        } else {
            freshness = "No data from the band yet"
        }
    }

    /// 7.2 is "7 h 12", as on the Today page.
    static func hours(_ value: Double) -> String {
        let minutes = Int((value * 60).rounded())
        return "\(minutes / 60) h \(String(format: "%02d", minutes % 60))"
    }

    static func whole(_ value: Double?) -> String? {
        value.map { String(Int($0.rounded())) }
    }

    static func ago(_ then: Date, _ now: Date) -> String {
        let minutes = max(Int(now.timeIntervalSince(then) / 60), 0)
        if minutes < 1 { return "just now" }
        if minutes < 60 { return "\(minutes) min ago" }
        if minutes < 48 * 60 { return "\(minutes / 60) h ago" }
        return "\(minutes / (24 * 60)) days ago"
    }

    /// "2026-12-27" is "Sun 27 Dec". Both formatters use UTC, so the date never shifts.
    static func date(_ day: String) -> String {
        let parser = DateFormatter(), printer = DateFormatter()
        for formatter in [parser, printer] {
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.timeZone = TimeZone(identifier: "UTC")
        }
        parser.dateFormat = "yyyy-MM-dd"
        printer.dateFormat = "EEE d MMM"
        return parser.date(from: day).map(printer.string) ?? day
    }
}

extension Summary.Row {
    init(_ label: String, _ value: String?, _ unit: String, _ tone: Today.Tone = .none) {
        self.init(label: label, value: value ?? "–", unit: value == nil ? "" : unit, tone: tone)
    }
}
