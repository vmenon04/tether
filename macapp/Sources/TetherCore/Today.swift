import Foundation

/// The answer of the server's `/api/today` (src/tether/api/today.py). A missing number is nil.
public struct Today: Decodable, Equatable, Sendable {
    /// Goes up only when a field is removed or changes meaning.
    public static let schema = 1

    public enum Tone: String, Decodable, Sendable { case good, fair, low, none }

    public struct Night: Decodable, Equatable, Sendable {
        public let asleepHours: Double?
        public let hrvMs: Double?
        public let restingHrBpm: Double?
        public let recovery: Double?
    }

    public struct Tones: Decodable, Equatable, Sendable {
        public let sleep: Tone
        public let recovery: Tone
    }

    /// How much of each ring is filled, 0 to 1.
    public struct Fills: Decodable, Equatable, Sendable {
        public let sleep: Double
        public let recovery: Double
    }

    public struct Yesterday: Decodable, Equatable, Sendable {
        public let strain: Double?
        public let steps: Double?
    }

    public struct SoFar: Decodable, Equatable, Sendable {
        public let activeMinutes: Double?
    }

    public struct Band: Decodable, Equatable, Sendable {
        public let newestDataAt: Date?
        public let stale: Bool
        public let batteryPercent: Int?
        public let batteryAt: Date?
    }

    public let schema: Int
    public let version: String
    public let day: String?  // yyyy-mm-dd, a calendar date with no time zone
    public let isToday: Bool
    public let night: Night
    public let tones: Tones
    public let fills: Fills?  // not before 0.23
    public let yesterday: Yesterday
    public let today: SoFar
    public let band: Band

    public enum Problem: Error { case newerSchema }

    public static func decode(_ data: Data) throws -> Today {
        struct Version: Decodable { let schema: Int }
        guard try JSONDecoder().decode(Version.self, from: data).schema == schema else {
            throw Problem.newerSchema
        }
        return try decoder().decode(Today.self, from: data)
    }
}

/// For the server's and the drain script's JSON: snake_case names, ISO 8601 times.
func decoder() -> JSONDecoder {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    decoder.dateDecodingStrategy = .custom { decoder in
        let text = try decoder.singleValueContainer().decode(String.self)
        // Python writes microseconds, which the formatter does not read. Whole seconds will do.
        let whole = text.replacingOccurrences(of: #"\.\d+"#, with: "", options: .regularExpression)
        guard let date = ISO8601DateFormatter().date(from: whole) else {
            throw DecodingError.dataCorrupted(
                .init(codingPath: decoder.codingPath, debugDescription: "not a time: \(text)"))
        }
        return date
    }
    return decoder
}
