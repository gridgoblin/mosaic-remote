import Foundation

public struct Marker: Codable, Equatable, Identifiable, Sendable {
    public var id: String
    public var start: Double
    public var end: Double?
    public var tags: [String]

    public init(id: String, start: Double, end: Double?, tags: [String]) {
        self.id = id
        self.start = start
        self.end = end
        self.tags = tags
    }
}

public struct VideoInfo: Codable, Equatable, Sendable {
    public var id: String
    public var name: String
    public var duration: Double
    public var fps: Double
}

public struct GridSize: Codable, Equatable, Sendable {
    public var rows: Int
    public var cols: Int

    public init(rows: Int, cols: Int) {
        self.rows = rows
        self.cols = cols
    }
}

public struct Playlist: Codable, Equatable, Sendable {
    public var folder: String?
    public var videos: [String]
    public var index: Int
}

public struct AudioInfo: Codable, Equatable, Sendable {
    public var codec: String
    public var config: String  // AudioSpecificConfig, base64
    public var rate: Int?
    public var channels: Int?

    public var configBytes: Data { Data(base64Encoded: config) ?? Data() }
}

/// The server's state (PROTOCOL.md, "State"). Missing fields take a default, so a
/// newer server with fields this app doesn't know, or without some, still works.
public struct ServerState: Codable, Equatable, Sendable {
    public var folders: [String] = []
    public var playlist = Playlist(folder: nil, videos: [], index: 0)
    public var video: VideoInfo?
    public var grid = GridSize(rows: 2, cols: 2)
    public var part: Double = 0
    public var position: Double = 0
    public var enlarged: Int?
    public var playing = false
    public var volume = 80
    public var muted = false
    public var audio: AudioInfo?
    public var markers: [Marker] = []
    public var tags: [String] = []

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        folders = (try? c.decodeIfPresent([String].self, forKey: .folders)) ?? []
        playlist = (try? c.decodeIfPresent(Playlist.self, forKey: .playlist))
            ?? Playlist(folder: nil, videos: [], index: 0)
        video = try? c.decodeIfPresent(VideoInfo.self, forKey: .video)
        grid = (try? c.decodeIfPresent(GridSize.self, forKey: .grid)) ?? GridSize(rows: 2, cols: 2)
        part = (try? c.decodeIfPresent(Double.self, forKey: .part)) ?? 0
        position = (try? c.decodeIfPresent(Double.self, forKey: .position)) ?? 0
        enlarged = try? c.decodeIfPresent(Int.self, forKey: .enlarged)
        playing = (try? c.decodeIfPresent(Bool.self, forKey: .playing)) ?? false
        volume = (try? c.decodeIfPresent(Int.self, forKey: .volume)) ?? 80
        muted = (try? c.decodeIfPresent(Bool.self, forKey: .muted)) ?? false
        audio = try? c.decodeIfPresent(AudioInfo.self, forKey: .audio)
        markers = (try? c.decodeIfPresent([Marker].self, forKey: .markers)) ?? []
        tags = (try? c.decodeIfPresent([String].self, forKey: .tags)) ?? []
    }

    /// The number of parts: one per tile of the grid.
    public var parts: Int { max(grid.rows * grid.cols, 1) }

    /// Where a tile's part starts in the video.
    public func offset(_ tile: Int) -> Double { Double(tile) * part }
}

/// The state as the server sends it: whole after `welcome`, then only what changed.
/// Fields sent as null (like `enlarged` back to the grid) become null.
public struct StateStore {
    private var raw: [String: Any] = [:]
    public private(set) var state = ServerState()

    public init() {}

    @discardableResult
    public mutating func apply(_ payload: Data) throws -> ServerState {
        let change = try Wire.json(payload)
        for (key, value) in change { raw[key] = value }
        let merged = try JSONSerialization.data(withJSONObject: raw)
        state = try JSONDecoder().decode(ServerState.self, from: merged)
        return state
    }

    public mutating func reset() {
        raw = [:]
        state = ServerState()
    }
}

/// What `browse` answers.
public struct BrowseResult: Decodable, Equatable, Sendable {
    public struct Video: Decodable, Equatable, Identifiable, Sendable {
        public var id: String
        public var name: String
        public var duration: Double?
        public var markers: Int?
    }

    public var folders: [String]
    public var videos: [Video]

    public static func from(_ result: Any?) -> BrowseResult? {
        guard let result, JSONSerialization.isValidJSONObject(result),
              let data = try? JSONSerialization.data(withJSONObject: result) else { return nil }
        return try? JSONDecoder().decode(BrowseResult.self, from: data)
    }
}

extension Marker {
    /// A marker as a command's result gives it.
    public static func from(_ result: Any?) -> Marker? {
        guard let result, JSONSerialization.isValidJSONObject(result),
              let data = try? JSONSerialization.data(withJSONObject: result) else { return nil }
        return try? JSONDecoder().decode(Marker.self, from: data)
    }
}

/// "1:02:03" or "2:03".
public func clock(_ seconds: Double) -> String {
    let total = max(Int(seconds.rounded(.down)), 0)
    let h = total / 3600, m = total / 60 % 60, s = total % 60
    return h > 0 ? String(format: "%d:%02d:%02d", h, m, s) : String(format: "%d:%02d", m, s)
}

/// "2:03.4": to a tenth of a second.
public func clockPrecise(_ seconds: Double) -> String {
    let tenths = max(Int((seconds * 10).rounded()), 0)
    return clock(Double(tenths / 10)) + ".\(tenths % 10)"
}

/// The last part of a folder or video id: its name.
public func idName(_ id: String) -> String {
    id.split(separator: "/").last.map(String.init) ?? id
}
