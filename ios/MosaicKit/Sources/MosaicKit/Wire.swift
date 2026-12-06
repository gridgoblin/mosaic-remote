import Foundation

/// The frame types of PROTOCOL.md.
public enum FrameType: UInt8 {
    case hello = 0x01
    case welcome = 0x02
    case command = 0x10
    case reply = 0x11
    case state = 0x20
    case video = 0x30
    case audio = 0x31
    case ping = 0x40
    case pong = 0x41
}

public enum WireError: Error, Equatable {
    case tooShort
    case tooLong(Int)
    case notJSON
}

/// Every message is a frame: type (u8), payload length (u32, big-endian), payload.
public enum Wire {
    public static let protocolVersion = 1
    public static let defaultPort: UInt16 = 47321
    public static let headerSize = 5
    public static let maxPayload = 16 << 20

    public static func frame(_ type: FrameType, _ payload: Data) -> Data {
        var data = Data(capacity: headerSize + payload.count)
        data.append(type.rawValue)
        data.append(contentsOf: bigEndian(UInt32(payload.count)))
        data.append(payload)
        return data
    }

    public static func jsonFrame(_ type: FrameType, _ object: [String: Any]) -> Data {
        let payload = (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8)
        return frame(type, payload)
    }

    /// The type byte and payload length of a 5-byte header.
    public static func header(_ data: Data) throws -> (type: UInt8, length: Int) {
        let bytes = [UInt8](data)
        guard bytes.count >= headerSize else { throw WireError.tooShort }
        let length = Int(bytes[1]) << 24 | Int(bytes[2]) << 16 | Int(bytes[3]) << 8 | Int(bytes[4])
        guard length <= maxPayload else { throw WireError.tooLong(length) }
        return (bytes[0], length)
    }

    public static func json(_ payload: Data) throws -> [String: Any] {
        guard let object = try? JSONSerialization.jsonObject(with: payload),
              let dict = object as? [String: Any] else { throw WireError.notJSON }
        return dict
    }

    static func bigEndian<T: FixedWidthInteger>(_ value: T) -> [UInt8] {
        withUnsafeBytes(of: value.bigEndian) { Array($0) }
    }
}

/// Reads big-endian numbers from bytes.
struct ByteReader {
    let bytes: [UInt8]
    var at = 0

    init(_ data: Data) { bytes = [UInt8](data) }

    mutating func u8() throws -> UInt8 {
        guard at + 1 <= bytes.count else { throw WireError.tooShort }
        defer { at += 1 }
        return bytes[at]
    }

    mutating func u16() throws -> UInt16 {
        let high = UInt16(try u8())
        let low = UInt16(try u8())
        return high << 8 | low
    }

    mutating func i64() throws -> Int64 {
        var value: UInt64 = 0
        for _ in 0..<8 { value = value << 8 | UInt64(try u8()) }
        return Int64(bitPattern: value)
    }

    func rest() -> Data { Data(bytes[min(at, bytes.count)...]) }
}

/// Where a tile sits in the decoded frame, and the video time it shows.
public struct TileInfo: Equatable, Sendable {
    public let time: Double  // seconds, video time
    public let x: Int, y: Int, width: Int, height: Int

    public init(time: Double, x: Int, y: Int, width: Int, height: Int) {
        self.time = time
        self.x = x
        self.y = y
        self.width = width
        self.height = height
    }
}

/// A video frame (PROTOCOL.md, "Video").
public struct VideoFrame: Sendable {
    public let keyframe: Bool
    public let still: Bool
    public let pts: Int64  // microseconds, on the stream's clock
    public let tiles: [TileInfo]
    public let accessUnit: Data  // H.264, Annex B

    public static func parse(_ payload: Data) throws -> VideoFrame {
        var reader = ByteReader(payload)
        let flags = try reader.u8()
        let pts = try reader.i64()
        let count = Int(try reader.u8())
        var tiles: [TileInfo] = []
        for _ in 0..<count {
            let time = try reader.i64()
            let x = Int(try reader.u16()), y = Int(try reader.u16())
            let w = Int(try reader.u16()), h = Int(try reader.u16())
            tiles.append(TileInfo(time: Double(time) / 1_000_000, x: x, y: y, width: w, height: h))
        }
        return VideoFrame(keyframe: flags & 1 != 0, still: flags & 2 != 0, pts: pts, tiles: tiles,
                          accessUnit: reader.rest())
    }
}

/// A sound frame: one raw AAC-LC frame (PROTOCOL.md, "Sound").
public struct AudioFrame: Sendable {
    public let pts: Int64  // microseconds, on the stream's clock
    public let data: Data

    public static func parse(_ payload: Data) throws -> AudioFrame {
        var reader = ByteReader(payload)
        let pts = try reader.i64()
        return AudioFrame(pts: pts, data: reader.rest())
    }
}
