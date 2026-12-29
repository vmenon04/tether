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

    /// A day of history is about 5,000 pages and takes about 6.5 minutes.
    static let secondsPerPage = 0.075

    public func text(now: Date) -> String {
        switch phase {
        case "reading":
            guard let pages = pagesPending else { return "Reading the band" }
            let left = Double(pages) * Self.secondsPerPage - now.timeIntervalSince(startedAt)
            let minutes = Int((left / 60).rounded(.up))
            if minutes <= 1 { return "Reading the band, almost done" }
            if minutes < 90 { return "Reading the band, about \(minutes) min left" }
            return "Reading the band, about \(Int((left / 3600).rounded())) h left"
        case "connecting": return "Connecting to the band"
        case "restoring": return "Finishing"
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
        struct Config: Decodable { let restore: Bool? }
        guard let config = read("auto-drain-config.json", as: Config.self) else { return false }
        return config.restore == false && drainState().lastSuccess != nil
    }
}

/// What the app can start with scripts/auto_drain.py. It has no other way to reach the band.
public enum DrainRequest: String, Equatable, Sendable {
    case scheduled = ""
    case now = "--now"
    case restore = "--restore"
    case clock = "--clock"

    public var arguments: [String] {
        ["scripts/auto_drain.py"] + (self == .scheduled ? [] : [rawValue])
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
    case "error", "no_history": "That didn't work. The log is auto-drain.log, in Library/Logs/tether."
    default: nil
    }
}
