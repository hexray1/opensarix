import Foundation
import Security

/// Stores the companion token in the macOS Keychain — never in
/// UserDefaults, a plist, or a file this app writes. The token value is
/// never logged or shown back in the UI.
public struct KeychainTokenStore: Sendable {
    public let service: String
    public let account: String

    public init(service: String = "sarix.companion", account: String = "companion-token") {
        self.service = service
        self.account = account
    }

    private var baseQuery: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
    }

    public func read() -> String? {
        var query = baseQuery
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data,
              let token = String(data: data, encoding: .utf8),
              !token.isEmpty
        else { return nil }
        return token
    }

    @discardableResult
    public func write(_ token: String) -> Bool {
        let data = Data(token.utf8)
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        ]
        let updateStatus = SecItemUpdate(baseQuery as CFDictionary, attributes as CFDictionary)
        if updateStatus == errSecSuccess { return true }
        guard updateStatus == errSecItemNotFound else { return false }
        var addQuery = baseQuery
        for (key, value) in attributes { addQuery[key] = value }
        return SecItemAdd(addQuery as CFDictionary, nil) == errSecSuccess
    }

    @discardableResult
    public func delete() -> Bool {
        let status = SecItemDelete(baseQuery as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}

/// Server URL / token resolution, kept pure so it is unit-testable.
public enum CompanionConfig {
    /// Matches `DEFAULT_PORT` in `sarix/companion.py` (8766; the overlay
    /// UI server owns 8765).
    public static let defaultBaseURL = URL(string: "http://127.0.0.1:8766")!

    public static let tokenEnvironmentKey = "SARIX_COMPANION_TOKEN"
    public static let urlEnvironmentKey = "SARIX_COMPANION_URL"
    public static let baseURLDefaultsKey = "companionBaseURL"

    /// Environment wins over Keychain (handy for `swift run` during
    /// development); empty strings count as unset.
    public static func resolveToken(
        environment: [String: String], keychainToken: String?
    ) -> String? {
        if let env = environment[tokenEnvironmentKey]?
            .trimmingCharacters(in: .whitespacesAndNewlines), !env.isEmpty {
            return env
        }
        return keychainToken
    }

    public static func resolveBaseURL(
        environment: [String: String], stored: String?
    ) -> URL {
        if let env = environment[urlEnvironmentKey],
           let url = validatedBaseURL(from: env) {
            return url
        }
        if let stored, let url = validatedBaseURL(from: stored) {
            return url
        }
        return defaultBaseURL
    }

    /// Accepts `127.0.0.1:8766`, `http://host:8766`, or an HTTPS reverse
    /// proxy URL with a path prefix. Rejects non-HTTP schemes and URLs
    /// without a host. A missing scheme defaults to `http://` because the
    /// companion server itself speaks plain HTTP on localhost/LAN.
    public static func validatedBaseURL(from raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let candidate = trimmed.contains("://") ? trimmed : "http://" + trimmed
        guard let url = URL(string: candidate),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host(percentEncoded: false), !host.isEmpty
        else { return nil }
        return url
    }

    public static func isLoopback(_ url: URL) -> Bool {
        guard let host = url.host(percentEncoded: false)?.lowercased() else { return false }
        return host == "localhost" || host == "127.0.0.1" || host == "::1"
            || host.hasPrefix("127.")
    }

    /// Plain HTTP to a non-loopback host exposes the token to that
    /// network — the UI warns before saving such a URL.
    public static func isCleartextRemote(_ url: URL) -> Bool {
        url.scheme?.lowercased() == "http" && !isLoopback(url)
    }
}
