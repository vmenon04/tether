import Foundation

/// The first-run setup: pair the band, then read it for the first time.
public struct Setup: Equatable, Sendable {
    public enum Step: Equatable, Sendable { case pair, read, done }

    public var step = Step.pair
    public var whoopApp = false
    /// What is going on, instead of the button.
    public var busy: String?
    public var problem: Problem?

    public init() {}

    public struct Problem: Equatable, Sendable {
        public let text: String
        public let fix: Warning.Fix?
    }

    /// A button's request ended, with the code the script recorded.
    public mutating func ended(_ request: DrainRequest, code: String?) {
        busy = nil
        problem = nil
        switch (request, code) {
        case (.clock, "clock_right"), (.clock, "clock_set"): step = .read
        case (.now, "drained"), (.reread, "drained"): step = .done
        default: problem = Self.problem(code)
        }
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
        return Problem(text: note(on: code) ?? note(on: "error") ?? "", fix: nil)
    }

    /// What reading takes: about 6.5 minutes for each day.
    public static func duration(weeks: Int) -> String {
        let minutes = Double(weeks * 7) * 6.5
        return minutes < 90 ? "about \(Int((minutes / 5).rounded()) * 5) minutes" : "about \(hours(minutes / 60)) hours"
    }

    private static func hours(_ value: Double) -> String {
        let halves = Int((value * 2).rounded())
        return halves % 2 == 0 ? "\(halves / 2)" : "\(halves / 2)½"
    }
}
