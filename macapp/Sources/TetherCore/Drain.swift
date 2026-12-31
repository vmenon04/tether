import Darwin
import Foundation

/// What scripts/auto_drain.py wrote about its runs (src/tether/band/autodrain.py, `State`).
public struct DrainState: Decodable, Equatable, Sendable {
    public var lastSuccess: Date?
    /// How the last drain ended: an `Outcome`'s name, in small letters.
    public var lastOutcomeCode: String?
    /// The same, for the last thing somebody asked for with a button.
    public var lastRequestCode: String?

    public init(lastSuccess: Date? = nil, lastOutcomeCode: String? = nil, lastRequestCode: String? = nil) {
        self.lastSuccess = lastSuccess
        self.lastOutcomeCode = lastOutcomeCode
        self.lastRequestCode = lastRequestCode
    }
}

/// `drain-progress.json`, which exists while the script runs.
public struct DrainProgress: Decodable, Equatable, Sendable {
    public let pid: Int32
    public let phase: String
    public let startedAt: Date
    public let pagesPending: Int?
    public let refused: Bool?

    /// A day of history is about 5,000 pages and takes about 6.5 minutes.
    static let secondsPerPage = 0.075

    public func fraction(now: Date) -> Double? {
        if phase == "restoring" { return 1 }
        guard phase == "reading", let pages = pagesPending, pages > 0 else { return nil }
        return min(max(now.timeIntervalSince(startedAt) / (Double(pages) * Self.secondsPerPage), 0), 0.98)
    }

    public func minutesLeft(now: Date) -> Int? {
        guard phase == "reading", let pages = pagesPending else { return nil }
        let left = Double(pages) * Self.secondsPerPage - now.timeIntervalSince(startedAt)
        return max(Int((left / 60).rounded(.up)), 1)
    }

    public func text(now: Date) -> String {
        switch phase {
        case "reading":
            guard let minutes = minutesLeft(now: now) else { return "Reading the band" }
            if minutes <= 1 { return "Reading the band, almost done" }
            if minutes < 90 { return "Reading the band, about \(minutes) min left" }
            return "Reading the band, about \(Int((Double(minutes) / 60).rounded())) h left"
        case "connecting": return "Connecting to the band"
        case "restoring": return "Finishing"
        case "found", "pairing": return "Pairing with the band"
        case "permission": return "Waiting for Bluetooth permission"
        default: return "Looking for the band"
        }
    }
}

extension Folder {
    public func drainState() -> DrainState {
        read("auto-drain-state.json", as: DrainState.self) ?? DrainState()
    }

    /// Nil when nothing runs, also if a killed run left its file behind.
    public func drainProgress() -> DrainProgress? {
        guard let progress = read("drain-progress.json", as: DrainProgress.self),
            kill(progress.pid, 0) == 0
        else { return nil }
        return progress
    }

    /// Whether the app may read the band by itself. Not before somebody has done it once with the
    /// button, which is when macOS asks for permission and the band is paired. And not while the
    /// WHOOP app is still used, which is when the position is put back: every drain unpairs it.
    public func drainsAutomatically() -> Bool {
        whoopAppUsed() == false && drainState().lastSuccess != nil
    }

    /// Nil without an install. The script restores the position unless told not to.
    public func whoopAppUsed() -> Bool? {
        struct Config: Decodable { let restore: Bool? }
        return read("auto-drain-config.json", as: Config.self).map { $0.restore ?? true }
    }
}

/// What the app can start with scripts/auto_drain.py. It has no other way to reach the band.
public enum DrainRequest: Equatable, Sendable {
    case scheduled, now, restore, clock
    /// Goes on for five minutes, until the band is in pairing mode.
    case pair
    /// With older nights that were handed over before. `confirmation` is what the person typed:
    /// scripts/band.py checks the word, not the app.
    case reread(weeks: Int, confirmation: String)

    public var arguments: [String] {
        let options: [String] =
            switch self {
            case .scheduled: []
            case .now: ["--now"]
            case .restore: ["--restore"]
            case .clock: ["--clock"]
            case .pair: ["--pair"]
            case .reread(let weeks, _): ["--now", "--reread-hours", "\(weeks * 7 * 24)"]
            }
        return ["scripts/auto_drain.py"] + options
    }

    public var input: String {
        if case .reread(_, let confirmation) = self { return confirmation + "\n" }
        return ""
    }
}

/// A sentence on how a button's request ended, or nil when the rest of the dropdown shows it.
public func note(on code: String?) -> String? {
    switch code {
    case "out_of_range":
        "No band found. Is it near this Mac, and Bluetooth off on the phone?"
    case "unreachable":
        "The band didn't accept this Mac. Tap it until it flashes blue, then try again straight away."
    case "incomplete":
        "The band disconnected. Everything read so far is saved, and the rest is still on the band."
    case "stopped": "Stopped. Everything read so far is saved."
    case "restored": "Done. You can open the WHOOP app again."
    case "clock_set": "The band's clock was wrong. It is set now, and the band records again."
    case "clock_right": "The band's clock is right."
    case "busy": "The band is being read already."
    case "no_history":
        "The band gave no history. If you asked for older nights, try again without them."
    case "error": "That didn't work. The log is auto-drain.log, in Library/Logs/tether."
    default: nil
    }
}
