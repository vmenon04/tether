import Foundation

/// Tether's folder on this Mac. The app only reads it; the installer and the drain write it.
public struct Folder: Sendable {
    public let url: URL

    public init(_ url: URL) { self.url = url }

    public static var standard: Folder {
        Folder(
            FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent("Library/Application Support/tether"))
    }

    /// `install.json` (src/tether/mac/install.py).
    public struct Install: Decodable, Equatable, Sendable {
        public let version: String
        public let apiUrl: URL
        public let grafanaUrl: URL
    }

    public func install() -> Install? {
        read("install.json", as: Install.self)
    }

    /// When the band was last read to the end (src/tether/band/autodrain.py, `State`).
    public func lastDrain() -> Date? {
        struct State: Decodable { let lastSuccess: Date? }
        return read("auto-drain-state.json", as: State.self)?.lastSuccess
    }

    private func read<T: Decodable>(_ name: String, as type: T.Type) -> T? {
        guard let data = try? Data(contentsOf: url.appendingPathComponent(name)) else { return nil }
        return try? decoder().decode(type, from: data)
    }
}
