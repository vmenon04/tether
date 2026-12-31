import Foundation

/// What `tether-mac backup` wrote (src/tether/mac/backup.py, `Status` and `write_target`).
public struct BackupState: Decodable, Equatable, Sendable {
    public var lastSuccess: Date?
    public var lastAttempt: Date?
    /// "running", "done", or what went wrong.
    public var code: String?
    public var copied: Int
    public var total: Int

    public init(lastSuccess: Date? = nil, lastAttempt: Date? = nil, code: String? = nil, copied: Int = 0, total: Int = 0) {
        (self.lastSuccess, self.lastAttempt, self.code) = (lastSuccess, lastAttempt, code)
        (self.copied, self.total) = (copied, total)
    }

    static let retryAfter: TimeInterval = 10 * 60
    /// The command leaves alone what was written in the last minute.
    static let settle: TimeInterval = 90

    /// Whether to start a backup: after each read of the band, once a day, and again when one failed.
    public func due(lastDrain: Date?, now: Date) -> Bool {
        if let lastAttempt, now.timeIntervalSince(lastAttempt) < Self.retryAfter { return false }
        guard let lastSuccess else { return true }
        if let lastDrain, lastDrain.addingTimeInterval(Self.settle) > lastSuccess,
            now.timeIntervalSince(lastDrain) >= Self.settle
        {
            return true
        }
        return now.timeIntervalSince(lastSuccess) >= 24 * 3600
    }
}

extension Folder {
    /// Where backups go, or nil while they are off.
    public func backupFolder() -> URL? {
        struct Config: Decodable { let folder: String }
        return read("backup-config.json", as: Config.self).map { URL(fileURLWithPath: $0.folder) }
    }

    /// The words that open the current backup.
    public func recoveryWords() -> RecoveryWords? {
        guard let backup = backupFolder()?.lastPathComponent,
            let text = try? String(contentsOf: url.appendingPathComponent("recovery-words/\(backup).txt"), encoding: .utf8)
        else { return nil }
        return RecoveryWords(text.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    public func backupState() -> BackupState {
        read("backup-state.json", as: BackupState.self) ?? BackupState()
    }
}

/// The recovery words, as the command writes them: with hyphens.
public struct RecoveryWords: Equatable, Sendable {
    public let text: String
    public init?(_ text: String) {
        guard text.split(separator: "-").count == 10 else { return nil }
        self.text = text
    }
    public var list: [String] { text.split(separator: "-").map(String.init) }
    public var spoken: String { list.joined(separator: " ") }

    /// On these days after turning backups on, the dropdown mentions words that were never saved.
    public static func remind(turnedOn: Date, saved: Bool, now: Date) -> Bool {
        let days = Int(now.timeIntervalSince(turnedOn) / 86400)
        return !saved && days > 0 && days <= 28 && days % 7 == 0
    }
}

/// The backup window: turning backups on, and later how they are doing.
public struct BackupSetup: Equatable, Sendable {
    public enum Step: Equatable, Sendable {
        case place, words
        /// Only for a person who goes on without saving the words.
        case unsaved
        case done
        /// Where the window starts once backups are on.
        case overview
    }

    public struct Place: Equatable, Sendable, Identifiable {
        public enum Kind: Equatable, Sendable { case iCloud, disk, folder }
        public let kind: Kind
        public let url: URL
        /// On the Mac's own disk and not copied anywhere, so lost together with it.
        public let onlyHere: Bool
        public var id: String { "\(kind)\(url.path)" }
        public init(_ kind: Kind, _ url: URL, onlyHere: Bool = false) {
            (self.kind, self.url, self.onlyHere) = (kind, url, onlyHere)
        }
        public var name: String {
            kind == .iCloud ? "iCloud Drive" : FileManager.default.displayName(atPath: url.path)
        }
    }

    public var step = Step.place
    public var places: [Place] = []
    public var chosen: Place?
    /// Making the key, which may first have to install the encryption program.
    public var working = false
    public var problem: String?
    public var words: RecoveryWords?
    public var saved = false
    /// What to say about how they were just saved.
    public var note = "Saved"
    /// Whether this Mac can send to a phone nearby.
    public var airDrop = true
    /// The words are looked at again, from the overview.
    public var again = false
    /// The words are in the backup folder too.
    public var keptWithBackup = false
    public var state = BackupState()

    public init(places: [Place] = []) {
        self.places = places
        chosen = places.first
    }

    public mutating func add(_ place: Place) {
        places.removeAll { $0.kind == .folder }
        places.append(place)
        chosen = place
    }

    public mutating func started() { (working, problem) = (true, nil) }

    /// What `tether-mac backup on --json` answered.
    public mutating func answered(_ data: Data) {
        struct Answer: Decodable { let words, text: String? }
        working = false
        let answer = try? JSONDecoder().decode(Answer.self, from: data)
        if let words = answer?.words.flatMap(RecoveryWords.init) {
            (self.words, step) = (words, .words)
        } else {
            problem = answer?.text ?? "That didn't work. Try again."
        }
    }
}
