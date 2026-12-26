import AppKit
import SarixCompanionCore
import UserNotifications

/// Menu-bar companion: status item, pending approvals, kill switch.
///
/// The app is a remote, not an operator — it records approval decisions
/// and can trip/reset the kill switch through the companion server. It
/// never executes an approved action; the Sarix core does that after
/// re-checking policy.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem!
    private let menu = NSMenu()
    private var pollTimer: Timer?

    private let tokenStore = KeychainTokenStore()
    private var lastStatus: CompanionStatus?
    private var pending: [Approval] = []
    private var lastError: String?
    private var isRefreshing = false
    private var refreshQueued = false
    private var knownPendingIDs: Set<String> = []
    private var hasLoadedOnce = false

    // MARK: - Lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(
            withLength: NSStatusItem.variableLength)
        menu.delegate = self
        // We set isEnabled by hand (e.g. Trip disabled while already
        // tripped); AppKit auto-enabling would undo that.
        menu.autoenablesItems = false
        statusItem.menu = menu
        updateStatusItem()
        rebuildMenu()
        requestNotificationPermissionIfBundled()
        refresh()

        // Poll for new approvals. `.common` mode keeps the timer firing
        // while the menu is open; the menu itself rebuilds on open.
        let timer = Timer(timeInterval: 5, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
        RunLoop.main.add(timer, forMode: .common)
        pollTimer = timer
    }

    func applicationWillTerminate(_ notification: Notification) {
        pollTimer?.invalidate()
    }

    // MARK: - Configuration

    private var baseURL: URL {
        CompanionConfig.resolveBaseURL(
            environment: ProcessInfo.processInfo.environment,
            stored: UserDefaults.standard.string(
                forKey: CompanionConfig.baseURLDefaultsKey))
    }

    private var token: String? {
        CompanionConfig.resolveToken(
            environment: ProcessInfo.processInfo.environment,
            keychainToken: tokenStore.read())
    }

    private var tokenFromEnvironment: Bool {
        let env = ProcessInfo.processInfo.environment[CompanionConfig.tokenEnvironmentKey]
        return !(env ?? "").isEmpty
    }

    private func makeClient() -> CompanionClient? {
        guard let token else { return nil }
        return CompanionClient(baseURL: baseURL, token: token)
    }

    // MARK: - Refresh

    func refresh() {
        guard !isRefreshing else {
            refreshQueued = true
            return
        }
        guard let client = makeClient() else {
            lastStatus = nil
            pending = []
            lastError = nil
            updateStatusItem()
            return
        }
        isRefreshing = true
        Task {
            do {
                async let status = client.status()
                async let approvals = client.approvals()
                let (newStatus, allApprovals) = try await (status, approvals)
                apply(status: newStatus, approvals: allApprovals)
            } catch {
                lastError = (error as? LocalizedError)?.errorDescription
                    ?? error.localizedDescription
                updateStatusItem()
            }
            isRefreshing = false
            if refreshQueued {
                refreshQueued = false
                refresh()
            }
        }
    }

    private func apply(status: CompanionStatus, approvals: [Approval]) {
        lastStatus = status
        lastError = nil
        let newPending = approvals.filter(\.isPending)
        if hasLoadedOnce {
            for approval in newPending where !knownPendingIDs.contains(approval.id) {
                notifyNewApproval(approval)
            }
        }
        pending = newPending
        knownPendingIDs = Set(newPending.map(\.id))
        hasLoadedOnce = true
        updateStatusItem()
    }

    // MARK: - Status item

    private func updateStatusItem() {
        guard let button = statusItem.button else { return }
        let symbol: String
        let tooltip: String
        if token == nil {
            symbol = "shield"
            tooltip = "Sarix Companion — token not set"
        } else if lastStatus?.killswitchTripped == true {
            symbol = "shield.slash.fill"
            tooltip = "Sarix Companion — kill switch TRIPPED"
        } else if lastError != nil {
            symbol = "exclamationmark.shield"
            tooltip = "Sarix Companion — server unreachable"
        } else if !pending.isEmpty {
            symbol = "shield.fill"
            tooltip = "Sarix Companion — \(pending.count) approval(s) pending"
        } else {
            symbol = "shield"
            tooltip = "Sarix Companion — connected, nothing pending"
        }
        button.image = NSImage(
            systemSymbolName: symbol, accessibilityDescription: tooltip)
        button.imagePosition = .imageLeading
        button.title = pending.isEmpty ? "" : " \(pending.count)"
        button.toolTip = tooltip
    }

    // MARK: - Menu

    func menuWillOpen(_ menu: NSMenu) {
        rebuildMenu()
        refresh()
    }

    private func rebuildMenu() {
        menu.removeAllItems()

        menu.addItem(infoItem("Sarix Companion", bold: true))
        if token == nil {
            menu.addItem(infoItem("Token not set — set it below to connect."))
        } else if let lastError {
            menu.addItem(infoItem("⚠ \(truncate(lastError, to: 70))"))
        } else if let status = lastStatus {
            if status.killswitchTripped {
                menu.addItem(infoItem("⛔ Kill switch TRIPPED — Sarix is stopped"))
            } else {
                menu.addItem(infoItem("● Connected — kill switch clear"))
            }
            menu.addItem(infoItem("Pending approvals: \(pending.count)"))
            if let audit = status.audit, audit.available == true, audit.ok == false {
                menu.addItem(infoItem("⚠ Audit log verification failed"))
            }
            if status.lanExposed == true {
                menu.addItem(infoItem("⚠ Server is exposed on LAN (plain HTTP)"))
            }
        } else {
            menu.addItem(infoItem("Connecting…"))
        }
        menu.addItem(.separator())

        if pending.isEmpty {
            menu.addItem(infoItem("No pending approvals"))
        } else {
            for approval in pending {
                menu.addItem(approvalItem(for: approval))
            }
        }
        menu.addItem(.separator())

        let tripped = lastStatus?.killswitchTripped == true
        let tripItem = actionItem(
            "Trip Kill Switch (stop Sarix now)", #selector(tripKillSwitch))
        tripItem.isEnabled = token != nil && !tripped
        menu.addItem(tripItem)

        let resetItem = actionItem(
            "Reset Kill Switch…", #selector(resetKillSwitch))
        resetItem.isEnabled = token != nil && tripped
        menu.addItem(resetItem)

        menu.addItem(actionItem("Refresh Now", #selector(refreshNow), key: "r"))
        menu.addItem(.separator())

        menu.addItem(infoItem("Server: \(baseURL.absoluteString)"))
        menu.addItem(actionItem("Set Server URL…", #selector(setServerURL)))
        menu.addItem(actionItem(
            token == nil ? "Set Token…" : "Replace Token…",
            #selector(setToken)))
        if token != nil && !tokenFromEnvironment {
            menu.addItem(actionItem("Clear Token", #selector(clearToken)))
        }
        menu.addItem(actionItem(
            "Open Companion Page in Browser", #selector(openCompanionPage)))
        menu.addItem(.separator())

        menu.addItem(actionItem("About Sarix Companion", #selector(showAbout)))
        menu.addItem(actionItem("Quit Sarix Companion", #selector(quit), key: "q"))
    }

    private func approvalItem(for approval: Approval) -> NSMenuItem {
        let tier = approval.tier.map { "[\($0)] " } ?? ""
        let item = NSMenuItem(
            title: truncate("\(tier)\(approval.title)", to: 56),
            action: nil, keyEquivalent: "")
        let submenu = NSMenu()
        if !approval.description.isEmpty {
            submenu.addItem(infoItem(truncate(approval.description, to: 90)))
        }
        if let kind = approval.action?.kind {
            submenu.addItem(infoItem("Action: \(kind)"))
        }
        if let source = approval.source {
            submenu.addItem(infoItem("Source: \(source)"))
        }
        if let minutes = approval.minutesUntilExpiry {
            submenu.addItem(infoItem("Expires in ~\(minutes) min"))
        }
        submenu.addItem(.separator())

        let approve = actionItem("Approve…", #selector(approveClicked(_:)))
        approve.representedObject = approval.id
        submenu.addItem(approve)

        let reject = actionItem("Reject", #selector(rejectClicked(_:)))
        reject.representedObject = approval.id
        submenu.addItem(reject)

        item.submenu = submenu
        return item
    }

    private func infoItem(_ title: String, bold: Bool = false) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        item.isEnabled = false
        if bold {
            item.attributedTitle = NSAttributedString(
                string: title,
                attributes: [.font: NSFont.boldSystemFont(ofSize: 13)])
        }
        return item
    }

    private func actionItem(
        _ title: String, _ action: Selector, key: String = ""
    ) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.target = self
        return item
    }

    private func truncate(_ text: String, to limit: Int) -> String {
        let singleLine = text.replacingOccurrences(of: "\n", with: " ")
        guard singleLine.count > limit else { return singleLine }
        return String(singleLine.prefix(limit - 1)) + "…"
    }

    // MARK: - Actions

    @objc private func refreshNow() { refresh() }

    @objc private func quit() { NSApp.terminate(nil) }

    @objc private func approveClicked(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String,
              let approval = pending.first(where: { $0.id == id })
        else { return }
        // Approving is the consequential direction — confirm with the
        // full, untruncated text first. Rejecting needs no confirmation.
        var message = approval.description.isEmpty
            ? approval.title : approval.description
        if let tier = approval.tier { message += "\n\nTier: \(tier)" }
        if let kind = approval.action?.kind { message += "\nAction: \(kind)" }
        message += "\n\nThe decision is recorded on the server; the Sarix "
            + "core re-checks policy before executing anything."
        guard confirm(
            title: "Approve: \(approval.title)", message: message,
            confirmTitle: "Approve")
        else { return }
        perform { client in _ = try await client.approve(id: id) }
    }

    @objc private func rejectClicked(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String else { return }
        perform { client in _ = try await client.reject(id: id) }
    }

    @objc private func tripKillSwitch() {
        // No confirmation: stopping is always safe, and the server trips
        // even if its audit write fails.
        perform { client in _ = try await client.tripKillSwitch() }
    }

    @objc private func resetKillSwitch() {
        guard confirm(
            title: "Reset the kill switch?",
            message: "Sarix will be allowed to act again. Only reset when "
                + "you know why it was stopped.",
            confirmTitle: "Reset Kill Switch")
        else { return }
        perform { client in _ = try await client.resetKillSwitch() }
    }

    /// Runs one server operation, then refreshes. Server errors (409 for
    /// an already-decided approval, 401 for a wrong token, audit
    /// fail-closed on reset, …) are shown verbatim.
    private func perform(
        _ operation: @escaping @Sendable (CompanionClient) async throws -> Void
    ) {
        guard let client = makeClient() else {
            showAlert(
                title: "Token not set",
                message: "Set the companion token first (menu → Set Token…).")
            return
        }
        Task {
            do {
                try await operation(client)
            } catch {
                showAlert(
                    title: "Sarix Companion",
                    message: (error as? LocalizedError)?.errorDescription
                        ?? error.localizedDescription)
            }
            refresh()
        }
    }

    // MARK: - Settings actions

    @objc private func setServerURL() {
        let message = "Companion server URL. Default is the local server "
            + "(http://127.0.0.1:8766). Plain HTTP to another machine "
            + "exposes your token to that network — prefer localhost, "
            + "Tailscale, or an HTTPS reverse proxy."
        guard let input = promptForText(
            title: "Set Server URL", message: message,
            initialValue: baseURL.absoluteString, secure: false)
        else { return }
        guard let url = CompanionConfig.validatedBaseURL(from: input) else {
            showAlert(
                title: "Invalid URL",
                message: "Use an http:// or https:// URL with a host, "
                    + "for example http://127.0.0.1:8766")
            return
        }
        if CompanionConfig.isCleartextRemote(url),
           !confirm(
               title: "Plain HTTP to a remote host?",
               message: "\(url.absoluteString) is not localhost and not "
                   + "HTTPS. Anyone on that network path can read your "
                   + "token and approvals. Continue anyway?",
               confirmTitle: "Use Anyway") {
            return
        }
        UserDefaults.standard.set(
            url.absoluteString, forKey: CompanionConfig.baseURLDefaultsKey)
        lastStatus = nil
        refresh()
    }

    @objc private func setToken() {
        var message = "Paste the companion token (from "
            + "~/.sarix/companion-token on the server machine). It is "
            + "stored in your macOS Keychain and never shown again."
        if tokenFromEnvironment {
            message += "\n\nNote: \(CompanionConfig.tokenEnvironmentKey) is "
                + "set in the environment and currently overrides the Keychain."
        }
        guard let input = promptForText(
            title: "Set Token", message: message,
            initialValue: "", secure: true)
        else { return }
        let trimmed = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 16 else {
            showAlert(
                title: "Token too short",
                message: "The companion server requires at least 16 "
                    + "characters. Generate one with: python3 -m "
                    + "sarix.companion --init-token-file "
                    + "~/.sarix/companion-token")
            return
        }
        guard tokenStore.write(trimmed) else {
            showAlert(
                title: "Keychain error",
                message: "The token could not be saved to the Keychain.")
            return
        }
        refresh()
    }

    @objc private func clearToken() {
        tokenStore.delete()
        lastStatus = nil
        pending = []
        knownPendingIDs = []
        updateStatusItem()
    }

    @objc private func openCompanionPage() {
        NSWorkspace.shared.open(baseURL)
    }

    @objc private func showAbout() {
        showAlert(
            title: "Sarix Companion",
            message: "Menu-bar remote for Sarix: approval decisions, kill "
                + "switch, and status from the companion server at "
                + "\(baseURL.absoluteString).\n\nIt records decisions only — "
                + "the Sarix core re-checks policy and executes. Token is "
                + "kept in the macOS Keychain.")
    }

    // MARK: - Alerts and prompts

    private func activateApp() {
        if #available(macOS 14.0, *) {
            NSApp.activate()
        } else {
            NSApp.activate(ignoringOtherApps: true)
        }
    }

    private func showAlert(title: String, message: String) {
        activateApp()
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.alertStyle = .informational
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }

    private func confirm(
        title: String, message: String, confirmTitle: String
    ) -> Bool {
        activateApp()
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.alertStyle = .warning
        alert.addButton(withTitle: confirmTitle)
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }

    private func promptForText(
        title: String, message: String, initialValue: String, secure: Bool
    ) -> String? {
        activateApp()
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: "Save")
        alert.addButton(withTitle: "Cancel")
        let field: NSTextField = secure
            ? NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
            : NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = initialValue
        alert.accessoryView = field
        alert.window.initialFirstResponder = field
        guard alert.runModal() == .alertFirstButtonReturn else { return nil }
        return field.stringValue
    }

    // MARK: - Notifications

    /// UserNotifications needs a bundled .app; a bare `swift run`
    /// executable has no bundle identifier and must not touch the API.
    private var notificationsAvailable: Bool {
        Bundle.main.bundleIdentifier != nil
    }

    private func requestNotificationPermissionIfBundled() {
        guard notificationsAvailable else { return }
        UNUserNotificationCenter.current().requestAuthorization(
            options: [.alert, .sound]) { _, _ in }
    }

    private func notifyNewApproval(_ approval: Approval) {
        guard notificationsAvailable else { return }
        let content = UNMutableNotificationContent()
        content.title = "Sarix approval pending"
        content.body = approval.title
        content.sound = .default
        let request = UNNotificationRequest(
            identifier: "sarix-approval-\(approval.id)",
            content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request)
    }
}
