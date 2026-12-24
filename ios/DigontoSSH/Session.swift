import Foundation
import Citadel
import Crypto
import NIOCore
import NIOSSH

enum SSHError: LocalizedError {
    case rejected(String), badKey(String)
    var errorDescription: String? {
        switch self { case .rejected(let s): return s; case .badKey(let s): return s }
    }
}

/// checks the server key against the one remembered for this server; asks the person on the first visit or when it changed
final class HostKeyCheck: NIOSSHClientServerAuthenticationDelegate, @unchecked Sendable {
    let hostPort: String
    let ask: @Sendable (String, Bool) async -> Bool
    init(hostPort: String, ask: @escaping @Sendable (String, Bool) async -> Bool) { self.hostPort = hostPort; self.ask = ask }

    func validateHostKey(hostKey: NIOSSHPublicKey, validationCompletePromise: EventLoopPromise<Void>) {
        let fp = HostStore.fingerprint(openSSH: String(openSSHPublicKey: hostKey))
        let known = HostStore.known(hostPort)
        if known == fp { validationCompletePromise.succeed(()); return }
        let hp = hostPort
        Task {
            if await ask(fp, known != nil) { HostStore.trust(hp, fp); validationCompletePromise.succeed(()) }
            else { validationCompletePromise.fail(SSHError.rejected("The server key was not trusted.")) }
        }
    }
}

enum Connect {
    /// a plain-language reason for a failed connection
    static func explain(_ error: Error, _ host: Host) -> String {
        let d = String(describing: error)
        let local = host.host.hasPrefix("192.168.") || host.host.hasPrefix("10.") || host.host.hasPrefix("172.") || host.host.hasSuffix(".local")
        if d.contains("NIOConnectionError") || d.contains("connectTimeout") || d.contains("Connection refused") {
            var t = "Can't reach \(host.host):\(host.port). Check the address and that the server is on."
            if local { t += " For a home-network server, allow Local Network for Digonto SSH (Settings > Privacy & Security > Local Network) and be on the same Wi-Fi or VPN." }
            return t
        }
        if d.lowercased().contains("auth") { return "Sign-in failed for \(host.user)@\(host.host): check the user name, password or key." }
        return "Not connected: \(error.localizedDescription)"
    }
    static func auth(_ h: Host, password: String?) throws -> SSHAuthenticationMethod {
        if h.useKey {
            let text = HostStore.privateKey(h)
            let pass = HostStore.passphrase(h)
            let dk = pass.isEmpty ? nil : Data(pass.utf8)
            if let k = try? Curve25519.Signing.PrivateKey(sshEd25519: text, decryptionKey: dk) { return .ed25519(username: h.user, privateKey: k) }
            if let k = try? Insecure.RSA.PrivateKey(sshRsa: text, decryptionKey: dk) { return .rsa(username: h.user, privateKey: k) }
            throw SSHError.badKey("This private key can't be read. Use an OpenSSH ed25519 or RSA key (-----BEGIN OPENSSH PRIVATE KEY-----).")
        }
        return .passwordBased(username: h.user, password: password ?? HostStore.password(h))
    }

    static func client(_ h: Host, password: String? = nil, ask: @escaping @Sendable (String, Bool) async -> Bool) async throws -> SSHClient {
        try await SSHClient.connect(host: h.host, port: h.port, authenticationMethod: try auth(h, password: password),
                                    hostKeyValidator: .custom(HostKeyCheck(hostPort: h.hostPort, ask: ask)),
                                    reconnect: .never, connectTimeout: .seconds(15))
    }
}
