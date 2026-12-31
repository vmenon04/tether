import Foundation
import Security
import TetherCore

/// The recovery words of each backup, in the Mac's own keychain. Only Tether may read them without
/// asking, and an update of Tether, signed with the same certificate, is the same app.
enum Keychain {
    /// `backup` is the name of the backup's folder, so that a new backup leaves the old words alone.
    private static func item(_ backup: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "Tether recovery words", kSecAttrAccount as String: backup,
        ]
    }

    static func save(_ words: RecoveryWords, for backup: String) -> Bool {
        var item = item(backup)
        SecItemDelete(item as CFDictionary)
        item[kSecValueData as String] = Data(words.text.utf8)
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    static func words(for backup: String) -> RecoveryWords? {
        var item = item(backup), found: CFTypeRef?
        item[kSecReturnData as String] = true
        guard SecItemCopyMatching(item as CFDictionary, &found) == errSecSuccess, let data = found as? Data
        else { return nil }
        return RecoveryWords(String(decoding: data, as: UTF8.self))
    }

    static func remove(_ backup: String) { SecItemDelete(item(backup) as CFDictionary) }
}
