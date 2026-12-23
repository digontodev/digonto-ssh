import Foundation
import Security
import CryptoKit

// Saved servers. The list lives in the app's settings; passwords and private keys live in the iPhone's Keychain.

struct Host: Codable, Identifiable, Hashable {
    var id = UUID().uuidString
    var name = ""
    var host = ""
    var port = 22
    var user = ""
    var useKey = false
    var group = ""
    var command = ""
    var title: String { name.isEmpty ? "\(user)@\(host)" : name }
    var hostPort: String { "\(host):\(port)" }
}

enum Keychain {
    static func set(_ value: String, _ key: String) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "digonto-ssh", kSecAttrAccount as String: key]
        SecItemDelete(base as CFDictionary)
        if value.isEmpty { return }
        var add = base
        add[kSecValueData as String] = Data(value.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(add as CFDictionary, nil)
    }

    static func get(_ key: String) -> String {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "digonto-ssh", kSecAttrAccount as String: key,
                                kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return "" }
        return String(data: d, encoding: .utf8) ?? ""
    }
}

final class HostStore: ObservableObject {
    @Published private(set) var hosts: [Host] = []
    private let key = "hosts"

    init() {
        if let d = UserDefaults.standard.data(forKey: key), let l = try? JSONDecoder().decode([Host].self, from: d) { hosts = l }
    }

    private func save() {
        hosts.sort { ($0.group.lowercased(), $0.title.lowercased()) < ($1.group.lowercased(), $1.title.lowercased()) }
        if let d = try? JSONEncoder().encode(hosts) { UserDefaults.standard.set(d, forKey: key) }
    }

    func put(_ h: Host, password: String?, privateKey: String?, passphrase: String?) {
        hosts.removeAll { $0.id == h.id }
        hosts.append(h)
        if let password { Keychain.set(password, "pw:\(h.id)") }
        if let privateKey { Keychain.set(privateKey, "key:\(h.id)") }
        if let passphrase { Keychain.set(passphrase, "kp:\(h.id)") }
        save()
    }

    func remove(_ h: Host) {
        hosts.removeAll { $0.id == h.id }
        for k in ["pw:", "key:", "kp:"] { Keychain.set("", k + h.id) }
        save()
    }

    static func password(_ h: Host) -> String { Keychain.get("pw:\(h.id)") }
    static func privateKey(_ h: Host) -> String { Keychain.get("key:\(h.id)") }
    static func passphrase(_ h: Host) -> String { Keychain.get("kp:\(h.id)") }

    // known server keys (trust on first use), the same fingerprint text as the desktop app
    static func known(_ hostPort: String) -> String? { UserDefaults.standard.string(forKey: "known:\(hostPort)") }
    static func trust(_ hostPort: String, _ fp: String) { UserDefaults.standard.set(fp, forKey: "known:\(hostPort)") }

    /// "SHA256:<base64 without =>" of the server key blob
    static func fingerprint(openSSH line: String) -> String {
        let parts = line.split(separator: " ")
        guard parts.count >= 2, let blob = Data(base64Encoded: String(parts[1])) else { return line }
        return "SHA256:" + Data(SHA256.hash(data: blob)).base64EncodedString().trimmingCharacters(in: CharacterSet(charactersIn: "="))
    }
}
