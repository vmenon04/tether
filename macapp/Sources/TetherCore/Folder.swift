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

    /// The version in use, with its Python and scripts.
    public var program: URL { url.appendingPathComponent("current") }
    public var python: URL { program.appendingPathComponent(".venv/bin/python") }

    func read<T: Decodable>(_ name: String, as type: T.Type) -> T? {
        guard let data = try? Data(contentsOf: url.appendingPathComponent(name)) else { return nil }
        return try? decoder().decode(type, from: data)
    }
}
