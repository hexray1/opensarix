import XCTest
@testable import SarixCompanionCore

final class CompanionCoreTests: XCTestCase {
    /// Sample payloads copied from the shapes `sarix/companion.py`
    /// actually returns (status / approvals / killswitch / error).
    func testDecodesStatus() throws {
        let json = """
        {
          "ok": true, "app": "Sarix", "companion": true,
          "started_at": "2026-12-26T04:00:00+00:00",
          "server_time": "2026-12-26T04:05:00+00:00",
          "killswitch_tripped": false,
          "pending_approvals": 2,
          "audit": {"available": true, "ok": true, "count": 41, "broken_at": null},
          "lan_exposed": false,
          "warning": "Sirf localhost par hai"
        }
        """
        let status = try JSONDecoder().decode(
            CompanionStatus.self, from: Data(json.utf8))
        XCTAssertTrue(status.ok)
        XCTAssertFalse(status.killswitchTripped)
        XCTAssertEqual(status.pendingApprovals, 2)
        XCTAssertEqual(status.audit?.count, 41)
        XCTAssertEqual(status.lanExposed, false)
    }

    func testDecodesApprovalsAndFiltersPending() throws {
        let json = """
        {
          "ok": true,
          "approvals": [
            {
              "id": "a1b2c3", "title": "Mail bhejo?", "description": "Draft ready hai",
              "action": {"kind": "mail_send", "to": "x@example.com"},
              "tier": "T3", "status": "pending", "source": "core",
              "created_at": "2026-12-26T04:00:00+00:00",
              "expires_at": "2026-12-26T05:00:00+00:00",
              "decided_at": null
            },
            {
              "id": "d4e5f6", "title": "Purana", "description": "",
              "action": null, "tier": null, "status": "approved",
              "source": "api",
              "created_at": "2026-12-26T03:00:00+00:00",
              "expires_at": null,
              "decided_at": "2026-12-26T03:01:00+00:00"
            }
          ]
        }
        """
        let response = try JSONDecoder().decode(
            ApprovalsResponse.self, from: Data(json.utf8))
        XCTAssertEqual(response.approvals.count, 2)
        let pending = response.approvals.filter(\.isPending)
        XCTAssertEqual(pending.map(\.id), ["a1b2c3"])
        XCTAssertEqual(pending.first?.action?.kind, "mail_send")
        XCTAssertEqual(pending.first?.tier, "T3")
        XCTAssertNotNil(pending.first?.expiryDate)
    }

    func testDecodesKillSwitchResult() throws {
        let json = #"{"ok": true, "killswitch_tripped": true, "audit_ok": false}"#
        let result = try JSONDecoder().decode(
            KillSwitchResult.self, from: Data(json.utf8))
        XCTAssertTrue(result.killswitchTripped)
        XCTAssertEqual(result.auditOk, false)
    }

    func testValidatedBaseURL() {
        XCTAssertEqual(
            CompanionConfig.validatedBaseURL(from: "127.0.0.1:8766")?.absoluteString,
            "http://127.0.0.1:8766")
        XCTAssertEqual(
            CompanionConfig.validatedBaseURL(from: " https://example.com/sarix/ ")?.absoluteString,
            "https://example.com/sarix/")
        XCTAssertNil(CompanionConfig.validatedBaseURL(from: ""))
        XCTAssertNil(CompanionConfig.validatedBaseURL(from: "ftp://example.com"))
        XCTAssertNil(CompanionConfig.validatedBaseURL(from: "http://"))
    }

    func testLoopbackAndCleartextDetection() {
        XCTAssertTrue(CompanionConfig.isLoopback(
            URL(string: "http://127.0.0.1:8766")!))
        XCTAssertTrue(CompanionConfig.isLoopback(
            URL(string: "http://localhost:8766")!))
        XCTAssertFalse(CompanionConfig.isCleartextRemote(
            URL(string: "http://127.0.0.1:8766")!))
        XCTAssertTrue(CompanionConfig.isCleartextRemote(
            URL(string: "http://192.168.1.10:8766")!))
        XCTAssertFalse(CompanionConfig.isCleartextRemote(
            URL(string: "https://192.168.1.10:8766")!))
    }

    func testTokenResolutionPrefersEnvironment() {
        XCTAssertEqual(
            CompanionConfig.resolveToken(
                environment: ["SARIX_COMPANION_TOKEN": " env-token "],
                keychainToken: "keychain-token"),
            "env-token")
        XCTAssertEqual(
            CompanionConfig.resolveToken(
                environment: ["SARIX_COMPANION_TOKEN": "  "],
                keychainToken: "keychain-token"),
            "keychain-token")
        XCTAssertNil(CompanionConfig.resolveToken(
            environment: [:], keychainToken: nil))
    }

    func testBaseURLResolutionFallsBackToDefault() {
        XCTAssertEqual(
            CompanionConfig.resolveBaseURL(environment: [:], stored: nil),
            CompanionConfig.defaultBaseURL)
        XCTAssertEqual(
            CompanionConfig.resolveBaseURL(
                environment: ["SARIX_COMPANION_URL": "http://localhost:9000"],
                stored: "http://127.0.0.1:8766").absoluteString,
            "http://localhost:9000")
        XCTAssertEqual(
            CompanionConfig.resolveBaseURL(
                environment: [:], stored: "ftp://example.com"),
            CompanionConfig.defaultBaseURL)
    }
}
