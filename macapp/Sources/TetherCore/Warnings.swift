import Foundation

/// Something that needs a person. The order of the cases is the order they are shown in
/// (docs/design/mac.md, "Warnings").
public enum Warning: Equatable, Sendable {
    case restoreFailed
    case noPermission
    case staleBond
    case noTransfer
    case serverDown
    case nothingRecorded(since: Date)
    case notRead(days: Int)
    case battery(Int)
    /// Nil: none was ever finished.
    case backupFull, notBackedUp(since: Date?, folderGone: Bool)
    case versionsDiffer

    public enum Fix: Equatable, Sendable {
        case run(DrainRequest)
        case openPrivacySettings, openBluetoothSettings, readMore, restartServer, restartApp, setUpBackup

        public var usesBand: Bool {
            if case .run = self { return true }
            return false
        }
    }

    /// Everything that applies now.
    public static func all(
        drain: DrainState, today: Today?, serverDownSince: Date?, appVersion: String?,
        serverVersion: String?, backup: BackupState? = nil, now: Date
    ) -> [Warning] {
        var found: [Warning] = []
        switch drain.lastOutcomeCode {
        case "restore_failed": found.append(.restoreFailed)
        case "no_permission": found.append(.noPermission)
        case "stale_bond": found.append(.staleBond)
        case "no_transfer": found.append(.noTransfer)
        default: break
        }
        if let since = serverDownSince, now.timeIntervalSince(since) >= 2 * 60 {
            found.append(.serverDown)
        }
        if let read = drain.lastSuccess {
            // Compared with when the band was read, not with now. The server needs a few
            // minutes to take in what was read.
            if let newest = today?.band.newestDataAt, read.timeIntervalSince(newest) >= 12 * 3600,
                now.timeIntervalSince(read) >= 30 * 60
            {
                found.append(.nothingRecorded(since: newest))
            }
            let hours = now.timeIntervalSince(read) / 3600
            if hours >= 48 { found.append(.notRead(days: Int(hours / 24))) }
        }
        if let percent = today?.band.batteryPercent, percent <= 15 { found.append(.battery(percent)) }
        if let backup { found += Self.backup(backup, now: now) }
        if let appVersion, let serverVersion, appVersion != serverVersion { found.append(.versionsDiffer) }
        return found
    }

    /// A disk that is unplugged for a day or two is no reason for a warning.
    private static func backup(_ state: BackupState, now: Date) -> [Warning] {
        guard let code = state.code, code != "running", code != "done" else { return [] }
        if code == "no_space" { return [.backupFull] }
        if let last = state.lastSuccess, now.timeIntervalSince(last) < 3 * 86400 { return [] }
        return [.notBackedUp(since: state.lastSuccess, folderGone: code == "folder_missing")]
    }

    /// The same for every occurrence, so that a notification isn't repeated for a new number.
    public var kind: String {
        switch self {
        case .restoreFailed: "restore"
        case .noPermission: "permission"
        case .staleBond: "bond"
        case .noTransfer: "transfer"
        case .serverDown: "server"
        case .nothingRecorded: "recording"
        case .notRead: "missing"
        case .battery: "battery"
        case .backupFull, .notBackedUp: "backup"
        case .versionsDiffer: "version"
        }
    }

    public func text(calendar: Calendar = .current) -> String {
        switch self {
        case .restoreFailed:
            return "Don't open the WHOOP app yet. The band's sync position wasn't put back."
        case .noPermission: return "Bluetooth is off for Tether."
        case .staleBond:
            return "This Mac remembers an old pairing. Forget WHOOP in Bluetooth settings, tap the "
                + "band until it flashes blue, then read it again."
        case .noTransfer: return "The band sent no history. Nothing is lost yet."
        case .serverDown: return "Tether's server isn't running."
        case .nothingRecorded(let since):
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.calendar = calendar
            formatter.timeZone = calendar.timeZone
            formatter.dateFormat = "EEEE HH:mm"
            return "The band has recorded nothing since \(formatter.string(from: since)). If you were "
                + "wearing it, its clock may need setting."
        case .notRead(let days): return "Not read for \(days) days. Bring the band near this Mac."
        case .battery(let percent): return "Band battery \(percent)%."
        case .backupFull: return "The backup folder is full."
        case .notBackedUp(let since, let gone):
            var text = "Your nights are not backed up."
            if let since {
                let formatter = DateFormatter()
                formatter.locale = Locale(identifier: "en_US_POSIX")
                formatter.calendar = calendar
                formatter.timeZone = calendar.timeZone
                formatter.dateFormat = "EEEE d MMMM"
                text = "Not backed up since \(formatter.string(from: since))."
            }
            return gone ? text + " The backup folder can't be found. Is the disk connected?" : text
        case .versionsDiffer: return "Restart Tether to finish updating."
        }
    }

    public var fix: (label: String, action: Fix)? {
        switch self {
        case .restoreFailed: ("Try again", .run(.restore))
        case .noPermission: ("Open Settings", .openPrivacySettings)
        case .staleBond: ("Open Settings", .openBluetoothSettings)
        case .noTransfer: ("Read more", .readMore)
        case .serverDown: ("Restart", .restartServer)
        case .nothingRecorded: ("Check the clock", .run(.clock))
        case .notRead, .battery: nil  // the button to read the band is below
        case .backupFull, .notBackedUp: ("Back up somewhere else", .setUpBackup)
        case .versionsDiffer: ("Restart", .restartApp)
        }
    }
}

/// Which warnings to notify about: each kind at most every 20 hours. `sent` says when each was.
public func dueNotifications(_ warnings: [Warning], sent: [String: Date], now: Date) -> [Warning] {
    warnings.filter { warning in
        guard warning != .versionsDiffer else { return false }
        return sent[warning.kind].map { now.timeIntervalSince($0) >= 20 * 3600 } ?? true
    }
}
