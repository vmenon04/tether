import Foundation

/// A backup that `tether-mac backup` made, found on a disk or in iCloud Drive.
public struct FoundBackup: Equatable, Sendable, Identifiable {
    public let url: URL
    public let place: String
    public let recordings: Int
    public let first, last: Date?
    /// The words are in the folder, so nobody has to type them.
    public let hasWords: Bool
    public var id: URL { url }

    public init(url: URL, place: String, recordings: Int, first: Date?, last: Date?, hasWords: Bool) {
        (self.url, self.place, self.recordings) = (url, place, recordings)
        (self.first, self.last, self.hasWords) = (first, last, hasWords)
    }

    /// Those in `folder`, which may also be the backup itself. Only names are read.
    public static func find(in folder: URL, place: String) -> [FoundBackup] {
        let files = FileManager.default
        func inside(_ url: URL) -> [URL] {
            (try? files.contentsOfDirectory(at: url, includingPropertiesForKeys: nil, options: .skipsHiddenFiles)) ?? []
        }
        let places = [folder] + inside(folder.appendingPathComponent("Tether Backup")) + inside(folder)
        var seen: Set<String> = []
        return places.filter {
            files.fileExists(atPath: $0.appendingPathComponent("key.age").path) && seen.insert($0.standardizedFileURL.path).inserted
        }.map { url in
            let names = inside(url.appendingPathComponent("captures")).map(\.lastPathComponent)
                .filter { $0.hasSuffix(".tar.gz.age") }
            let days = names.compactMap { day.date(from: String($0.prefix(8))) }
            return FoundBackup(
                url: url, place: place, recordings: names.count, first: days.min(), last: days.max(),
                hasWords: files.fileExists(atPath: url.appendingPathComponent("recovery-words.txt").path))
        }
    }

    private static func formatter(_ format: String) -> DateFormatter {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = format
        return formatter
    }
    private static let day = formatter("yyyyMMdd"), shown = formatter("d MMMM yyyy"), short = formatter("d MMMM")

    /// "71 recordings, 12 November to 21 December 2026"
    public var text: String {
        let count = recordings == 1 ? "1 recording" : "\(recordings) recordings"
        guard let first, let last else { return count }
        let (from, to) = (Self.shown.string(from: first), Self.shown.string(from: last))
        if from == to { return "\(count), \(from)" }
        let sameYear = from.suffix(4) == to.suffix(4)
        return "\(count), \(sameYear ? Self.short.string(from: first) : from) to \(to)"
    }
}

/// The 2,048 words that recovery words are made of (src/tether/mac/words.txt).
public struct WordList: Equatable, Sendable {
    let words: [String]
    public init(_ text: String) { words = text.split(whereSeparator: \.isWhitespace).map(String.init) }

    /// The word itself, or the only one that starts like this. A word that isn't in the list is
    /// never swapped for a similar one: that would hide a mistake.
    public func completion(of typed: String) -> String? {
        guard !typed.isEmpty else { return nil }
        if words.contains(typed) { return typed }
        let fitting = words.filter { $0.hasPrefix(typed) }
        return fitting.count == 1 ? fitting[0] : nil
    }
}

/// The window that brings a backup back.
public struct Restore: Equatable, Sendable {
    public enum Step: Equatable, Sendable { case looking, choose, words, working, done }

    public var step = Step.looking
    public var found: [FoundBackup] = []
    public var chosen: FoundBackup?
    public var typed = Array(repeating: "", count: 10)
    /// The word the person is at.
    public var at: Int? = 0
    public var problem: String?
    public var done = 0, total = 0
    public var added = 0, damaged = 0
    public var list: WordList

    public init(list: WordList = WordList("")) { self.list = list }

    public mutating func received(_ found: [FoundBackup]) {
        self.found = found
        chosen = found.count == 1 ? found[0] : chosen.flatMap { found.contains($0) ? $0 : nil }
        problem = nil
        // One backup leaves nothing to choose, unless its words are with it: then this is where
        // the person says go.
        if step == .looking, let chosen, !chosen.hasWords { step = .words } else { step = .choose }
    }

    /// All ten, when each is a word from the list.
    public var words: String? {
        let meant = typed.compactMap { list.completion(of: $0) }
        return meant.count == 10 ? meant.joined(separator: "-") : nil
    }

    /// A field changed: by a letter, a space that ends the word, or several words pasted.
    public mutating func type(_ text: String, at index: Int) {
        problem = nil
        let parts = Self.words(in: text)
        if parts.count > 1 {
            _ = fill(parts, from: parts.count == 10 ? 0 : index)
        } else if text.last?.isWhitespace == true, let word = parts.first {
            typed[index] = word
            next(after: index)
        } else {
            typed[index] = parts.first ?? ""
        }
    }

    /// Return, or a space: finish the word and go on to the next.
    public mutating func next(after index: Int) {
        if let word = list.completion(of: typed[index]) { typed[index] = word }
        at = index < 9 ? index + 1 : nil
    }

    /// From a dropped card, or the clipboard. False if these are not ten recovery words.
    public mutating func fill(_ text: String) -> Bool {
        let parts = Self.words(in: text)
        guard parts.count == 10, parts.allSatisfy({ list.completion(of: $0) != nil }) else { return false }
        return fill(parts, from: 0)
    }

    private mutating func fill(_ parts: [String], from index: Int) -> Bool {
        for (offset, part) in parts.enumerated() where index + offset < 10 {
            typed[index + offset] = list.completion(of: part) ?? part
        }
        (at, problem) = (index + parts.count < 10 ? index + parts.count : nil, nil)
        return true
    }

    private static func words(in text: String) -> [String] {
        text.lowercased().split { !("a"..."z").contains($0) }.map(String.init)
    }

    public mutating func started() { (step, done, total, problem) = (.working, 0, 0, nil) }

    /// One line of what `tether-mac restore --json` prints.
    public mutating func read(_ line: Data) {
        struct Line: Decodable { let done, total, added, damaged: Int?, text: String? }
        guard let line = try? JSONDecoder().decode(Line.self, from: line) else { return }
        if let done = line.done, let total = line.total { (self.done, self.total) = (done, total) }
        if let added = line.added { (self.added, damaged, step) = (added, line.damaged ?? 0, .done) }
        if let text = line.text { failed(text) }
    }

    /// The command ended. Without a last word from it, something went wrong.
    public mutating func ended() {
        if step == .working { failed("That didn't work. What came back so far is kept. Try again.") }
    }

    private mutating func failed(_ text: String) {
        problem = text
        step = chosen?.hasWords == true ? .choose : .words
    }
}
