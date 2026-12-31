import Foundation

/// The first-run setup: a question, pairing, the first read, and the first night.
public struct Setup: Equatable, Sendable {
    public enum Step: Int, Equatable, Sendable, CaseIterable { case question, pair, read, finish }

    /// What the band is doing while the app waits for it.
    public enum Pairing: Equatable, Sendable {
        case looking, stillLooking
        /// It is there, but not in pairing mode.
        case refused
        case found, accepting, permission
    }

    /// How far the first read is. Nil values: not known yet.
    public struct Reading: Equatable, Sendable {
        public var fraction: Double?
        public var minutesLeft: Int?
        public init(fraction: Double? = nil, minutesLeft: Int? = nil) {
            (self.fraction, self.minutesLeft) = (fraction, minutesLeft)
        }
    }

    public struct Problem: Equatable, Sendable {
        public let text: String
        public let fix: Warning.Fix?
    }

    public var step = Step.question
    public var whoopApp = false
    /// Set while the app looks for the band.
    public var pairing: Pairing?
    /// Set while the band is read for the first time.
    public var reading: Reading?
    public var problem: Problem?
    /// The last step: the numbers, once the server has them.
    public var today: Today?
    /// The server had the data, or enough time, and there is still no night.
    public var noNight = false
    private var readAt: Date?

    public init() {}

    public var running: Bool { pairing != nil || reading != nil }
    /// The band has been read, and its nights are being worked out.
    public var waiting: Bool { step == .finish && today == nil && !noNight }

    public mutating func started(_ request: DrainRequest) {
        switch (step, request) {
        case (.pair, .pair): pairing = .looking
        case (.read, .now), (.read, .reread): reading = Reading()
        default: return
        }
        problem = nil
    }

    static let patience: TimeInterval = 30

    public mutating func follow(_ progress: DrainProgress, now: Date) {
        if pairing != nil {
            pairing =
                switch progress.phase {
                case "found": .found
                case "pairing": .accepting
                case "permission": .permission
                default:
                    if progress.refused == true {
                        .refused
                    } else {
                        now.timeIntervalSince(progress.startedAt) < Self.patience ? .looking : .stillLooking
                    }
                }
        } else if reading != nil {
            reading = Reading(fraction: progress.fraction(now: now), minutesLeft: progress.minutesLeft(now: now))
        }
    }

    /// A request ended, with the code the script recorded. One that is not of this step, such as
    /// the dropdown's button, changes nothing.
    public mutating func ended(_ request: DrainRequest, code: String?, now: Date) {
        guard running else { return }
        (pairing, reading) = (nil, nil)
        switch (request, code) {
        case (.pair, "clock_right"), (.pair, "clock_set"): step = .read
        case (.now, "drained"), (.reread, "drained"): (step, readAt) = (.finish, now)
        case (.pair, "stopped"): break
        default: problem = Self.problem(code)
        }
    }

    /// How old the newest data may be to be the read's own: the band may just have been off.
    static let recent: TimeInterval = 2 * 3600
    static let longEnough: TimeInterval = 6 * 60

    /// The server answered while `waiting`.
    public mutating func received(_ data: Today, now: Date) {
        guard waiting, let readAt else { return }
        let imported = data.band.newestDataAt.map { $0 > readAt.addingTimeInterval(-Self.recent) } ?? false
        guard imported || now.timeIntervalSince(readAt) > Self.longEnough else { return }
        if data.day == nil { noNight = true } else { today = data }
    }

    /// The server did not answer in all that time.
    public mutating func gaveUp(now: Date) {
        if waiting, let readAt, now.timeIntervalSince(readAt) > Self.longEnough { noNight = true }
    }

    static func problem(_ code: String?) -> Problem {
        let warning: Warning? =
            switch code {
            case "no_permission": .noPermission
            case "stale_bond": .staleBond
            case "no_transfer": .noTransfer
            case "restore_failed": .restoreFailed
            default: nil
            }
        if let warning { return Problem(text: warning.text(), fix: warning.fix?.action) }
        if code == "unreachable" {
            return Problem(text: "The band never flashed blue, so it couldn't pair. Try again, and tap harder.", fix: nil)
        }
        return Problem(text: note(on: code) ?? note(on: "error") ?? "", fix: nil)
    }
}
