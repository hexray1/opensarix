import Foundation

/// Wire models for the Sarix companion server (`sarix/companion.py`).
/// Field names match the Python server's JSON exactly; unknown fields are
/// ignored by `Decodable`, so server additions do not break this client.

public struct CompanionStatus: Decodable, Sendable {
    public let ok: Bool
    public let app: String?
    public let startedAt: String?
    public let serverTime: String?
    public let killswitchTripped: Bool
    public let pendingApprovals: Int
    public let audit: AuditInfo?
    public let lanExposed: Bool?
    public let warning: String?

    public struct AuditInfo: Decodable, Sendable {
        public let available: Bool?
        public let ok: Bool?
        public let count: Int?
    }

    private enum CodingKeys: String, CodingKey {
        case ok
        case app
        case startedAt = "started_at"
        case serverTime = "server_time"
        case killswitchTripped = "killswitch_tripped"
        case pendingApprovals = "pending_approvals"
        case audit
        case lanExposed = "lan_exposed"
        case warning
    }
}

public struct Approval: Decodable, Identifiable, Sendable {
    public let id: String
    public let title: String
    public let description: String
    public let action: ActionInfo?
    public let tier: String?
    public let status: String
    public let source: String?
    public let createdAt: String?
    public let expiresAt: String?
    public let decidedAt: String?

    /// The server stores `action` as an arbitrary dict; only `kind` is
    /// shown in the menu. Execution is the core's job, never this app's.
    public struct ActionInfo: Decodable, Sendable {
        public let kind: String?
    }

    private enum CodingKeys: String, CodingKey {
        case id
        case title
        case description
        case action
        case tier
        case status
        case source
        case createdAt = "created_at"
        case expiresAt = "expires_at"
        case decidedAt = "decided_at"
    }

    public var isPending: Bool { status == "pending" }

    public var expiryDate: Date? {
        guard let expiresAt else { return nil }
        return Approval.parseISO8601(expiresAt)
    }

    /// Whole minutes until expiry, or nil when there is no expiry / it has
    /// already passed. Negative values are clamped to nil so the menu
    /// never shows "-3 min left".
    public var minutesUntilExpiry: Int? {
        guard let expiryDate else { return nil }
        let seconds = expiryDate.timeIntervalSinceNow
        guard seconds > 0 else { return nil }
        return Int(seconds / 60)
    }

    static func parseISO8601(_ value: String) -> Date? {
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        if let date = plain.date(from: value) { return date }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return fractional.date(from: value)
    }
}

struct ApprovalsResponse: Decodable {
    let ok: Bool
    let approvals: [Approval]
}

struct ApprovalResponse: Decodable {
    let ok: Bool
    let approval: Approval
}

public struct KillSwitchResult: Decodable, Sendable {
    public let ok: Bool
    public let killswitchTripped: Bool
    public let auditOk: Bool?

    private enum CodingKeys: String, CodingKey {
        case ok
        case killswitchTripped = "killswitch_tripped"
        case auditOk = "audit_ok"
    }
}

struct ErrorResponse: Decodable {
    let ok: Bool
    let error: String?
}
