import Foundation

/// What the QR code of `mosaic-remote serve --pair` holds:
/// mosaic-remote://<address>:<port>?token=<token>&fp=<certificate SHA-256, hex>
public struct PairingLink: Equatable, Sendable {
    public let host: String
    public let port: UInt16
    public let token: String
    public let fingerprint: String  // lowercase hex

    public init?(_ text: String) {
        guard let parts = URLComponents(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              parts.scheme == "mosaic-remote",
              let host = parts.host, !host.isEmpty else { return nil }
        let items = parts.queryItems ?? []
        guard let token = items.first(where: { $0.name == "token" })?.value, !token.isEmpty,
              let fp = items.first(where: { $0.name == "fp" })?.value?.lowercased(),
              fp.count == 64, fp.allSatisfy({ $0.isHexDigit }) else { return nil }
        self.host = host
        self.port = UInt16(parts.port ?? Int(Wire.defaultPort))
        self.token = token
        self.fingerprint = fp
    }
}

/// What the app keeps after pairing (in the Keychain).
public struct Credentials: Codable, Equatable, Sendable {
    public var host: String
    public var port: UInt16
    public var fingerprint: String
    public var device: String  // this phone's id, made once
    public var secret: String

    public init(host: String, port: UInt16, fingerprint: String, device: String, secret: String) {
        self.host = host
        self.port = port
        self.fingerprint = fingerprint
        self.device = device
        self.secret = secret
    }
}

/// Lowercase hex of bytes (fingerprints).
public func hex(_ data: Data) -> String {
    data.map { String(format: "%02x", $0) }.joined()
}
