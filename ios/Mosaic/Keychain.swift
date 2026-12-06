import Foundation
import MosaicKit
import Security

/// The pairing (address, port, fingerprint, secret) and this phone's id, in the Keychain.
enum Keychain {
    private static let service = "io.github.gridgoblin.mosaic"

    static func loadCredentials() -> Credentials? {
        guard let data = read("pairing") else { return nil }
        return try? JSONDecoder().decode(Credentials.self, from: data)
    }

    static func save(_ credentials: Credentials) {
        if let data = try? JSONEncoder().encode(credentials) {
            write("pairing", data)
        }
    }

    static func forget() {
        delete("pairing")
    }

    /// This phone's id: made once, kept even when it forgets a computer.
    static func deviceID() -> String {
        if let data = read("device"), let id = String(data: data, encoding: .utf8) {
            return id
        }
        let id = UUID().uuidString
        write("device", Data(id.utf8))
        return id
    }

    private static func query(_ account: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    private static func read(_ account: String) -> Data? {
        var q = query(account)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &item) == errSecSuccess else { return nil }
        return item as? Data
    }

    private static func write(_ account: String, _ data: Data) {
        delete(account)
        var q = query(account)
        q[kSecValueData as String] = data
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(q as CFDictionary, nil)
    }

    private static func delete(_ account: String) {
        SecItemDelete(query(account) as CFDictionary)
    }
}
