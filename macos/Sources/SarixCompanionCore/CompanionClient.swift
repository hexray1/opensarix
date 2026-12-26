import Foundation

public enum CompanionError: Error, LocalizedError, Sendable {
    /// Server answered with a non-2xx status. `message` is the server's
    /// own `error` string when it sent one (it never contains the token).
    case server(status: Int, message: String)
    /// No HTTP answer at all: server down, wrong URL, network blocked.
    case unreachable(String)
    case invalidResponse

    public var errorDescription: String? {
        switch self {
        case let .server(status, message):
            return "Server error \(status): \(message)"
        case let .unreachable(detail):
            return "Companion server unreachable: \(detail)"
        case .invalidResponse:
            return "Companion server sent a response this app could not read."
        }
    }

    public var isUnauthorized: Bool {
        if case let .server(status, _) = self { return status == 401 }
        return false
    }
}

/// Talks to `sarix/companion.py` over HTTP with a Bearer token.
///
/// This client only records decisions — approve/reject, kill-switch
/// trip/reset, status. It never executes an approved action; the Sarix
/// core re-checks policy and executes (same rule as the web companion).
/// The token is sent only in the `Authorization` header, never in a URL,
/// and is never logged.
public struct CompanionClient: Sendable {
    public let baseURL: URL
    private let token: String
    private let session: URLSession

    public init(baseURL: URL, token: String, session: URLSession? = nil) {
        self.baseURL = baseURL
        self.token = token
        if let session {
            self.session = session
        } else {
            let config = URLSessionConfiguration.ephemeral
            config.timeoutIntervalForRequest = 5
            config.timeoutIntervalForResource = 10
            config.waitsForConnectivity = false
            self.session = URLSession(configuration: config)
        }
    }

    public func status() async throws -> CompanionStatus {
        try await request(path: ["api", "status"], method: "GET", body: nil)
    }

    /// All approvals the server knows about (any status). Callers filter
    /// `isPending` for display; decided items stay visible to the core.
    public func approvals() async throws -> [Approval] {
        let response: ApprovalsResponse = try await request(
            path: ["api", "approvals"], method: "GET", body: nil)
        return response.approvals
    }

    @discardableResult
    public func approve(id: String) async throws -> Approval {
        let response: ApprovalResponse = try await request(
            path: ["api", "approvals", id, "approve"], method: "POST",
            body: Data("{}".utf8))
        return response.approval
    }

    @discardableResult
    public func reject(id: String) async throws -> Approval {
        let response: ApprovalResponse = try await request(
            path: ["api", "approvals", id, "reject"], method: "POST",
            body: Data("{}".utf8))
        return response.approval
    }

    /// Tripping never asks for confirmation — stopping is always safe.
    @discardableResult
    public func tripKillSwitch(reason: String = "macOS menu bar") async throws -> KillSwitchResult {
        let body = try JSONEncoder().encode(["reason": reason])
        return try await request(
            path: ["api", "killswitch", "trip"], method: "POST", body: body)
    }

    /// The server requires `{"confirm": true}` and fails closed if its
    /// audit log cannot be written. The UI confirms with the user first.
    @discardableResult
    public func resetKillSwitch() async throws -> KillSwitchResult {
        let body = try JSONEncoder().encode(["confirm": true])
        return try await request(
            path: ["api", "killswitch", "reset"], method: "POST", body: body)
    }

    private func request<T: Decodable>(
        path: [String], method: String, body: Data?
    ) async throws -> T {
        var url = baseURL
        for component in path {
            url = url.appending(path: component)
        }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch let error as URLError {
            throw CompanionError.unreachable(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw CompanionError.invalidResponse
        }
        guard (200..<300).contains(http.statusCode) else {
            let message = (try? JSONDecoder().decode(ErrorResponse.self, from: data))?
                .error ?? HTTPURLResponse.localizedString(forStatusCode: http.statusCode)
            throw CompanionError.server(status: http.statusCode, message: message)
        }
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            throw CompanionError.invalidResponse
        }
    }
}
