import Foundation

/// What the app knows at the moment.
public enum Status: Equatable, Sendable {
    case loading
    case notInstalled
    case ready(Summary, Today)
    /// No answer, or the server can't reach its database.
    case down
    /// The server is newer than this app understands.
    case appTooOld
}

public struct Server: Sendable {
    public typealias Get = @Sendable (URL) async throws -> (Data, Int)

    let folder: Folder
    let get: Get

    public init(folder: Folder, get: @escaping Get = Server.fetch) {
        self.folder = folder
        self.get = get
    }

    public func status(now: Date = Date()) async -> Status {
        // Read each time: an update can change the address.
        guard let install = folder.install() else { return .notInstalled }
        do {
            let (data, code) = try await get(install.apiUrl.appendingPathComponent("api/today"))
            guard code == 200 else { return .down }
            let today = try Today.decode(data)
            return .ready(Summary(today, lastDrain: folder.drainState().lastSuccess, now: now), today)
        } catch Today.Problem.newerSchema {
            return .appTooOld
        } catch {
            return .down
        }
    }

    public static let fetch: Get = { url in
        // Nothing is kept on disk: these are health data.
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 10
        let session = URLSession(configuration: configuration)
        defer { session.finishTasksAndInvalidate() }
        let (data, response) = try await session.data(from: url)
        return (data, (response as? HTTPURLResponse)?.statusCode ?? 0)
    }
}

/// How long to wait before asking again.
public func delay(after status: Status) -> TimeInterval {
    if case .ready = status { return 5 * 60 }
    return 15
}

/// Whether a link stays in the app's window: only the server's own pages do.
public func staysInWindow(_ url: URL, server: URL) -> Bool {
    url.scheme == server.scheme && url.host == server.host && url.port == server.port
}
