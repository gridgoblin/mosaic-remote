import Foundation

/// Byte work on H.264 for VideoToolbox: the server sends Annex B (start codes), with
/// SPS and PPS before every keyframe; VideoToolbox takes length-prefixed NAL units
/// (AVCC), and the SPS and PPS in a format description.
public enum H264 {
    public static let sps: UInt8 = 7
    public static let pps: UInt8 = 8
    public static let aud: UInt8 = 9

    /// The NAL units of an Annex B access unit, without their start codes.
    public static func nalUnits(_ data: Data) -> [Data] {
        let bytes = [UInt8](data)
        var units: [Data] = []
        var start: Int?
        var i = 0
        while i + 2 < bytes.count {
            if bytes[i] == 0, bytes[i + 1] == 0, bytes[i + 2] == 1 {
                if let s = start {
                    var end = i
                    if end > s, bytes[end - 1] == 0 { end -= 1 }  // a 4-byte start code
                    units.append(Data(bytes[s..<end]))
                }
                i += 3
                start = i
                continue
            }
            i += 1
        }
        if let s = start, s < bytes.count {
            units.append(Data(bytes[s...]))
        }
        return units.filter { !$0.isEmpty }
    }

    public static func type(_ unit: Data) -> UInt8 {
        (unit.first ?? 0) & 0x1F
    }

    /// The units VideoToolbox decodes, each after its length (4 bytes, big-endian):
    /// everything but SPS, PPS and access unit delimiters.
    public static func avcc(_ units: [Data]) -> Data {
        var out = Data()
        for unit in units where ![sps, pps, aud].contains(type(unit)) {
            out.append(contentsOf: Wire.bigEndian(UInt32(unit.count)))
            out.append(unit)
        }
        return out
    }

    /// The SPS and PPS among these units, if both are there.
    public static func parameterSets(_ units: [Data]) -> (sps: Data, pps: Data)? {
        guard let s = units.first(where: { type($0) == sps }),
              let p = units.first(where: { type($0) == pps }) else { return nil }
        return (s, p)
    }
}
