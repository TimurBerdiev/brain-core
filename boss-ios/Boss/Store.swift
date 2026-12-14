import Foundation
import BackgroundTasks
import Security
import SwiftUI
import UserNotifications
import WidgetKit

/// The token lives in the Keychain, never in UserDefaults or a backup in plain text.
enum Keychain {
    private static let service = "dev.braincore.boss.token"
    static func get() -> String {
        var out: CFTypeRef?
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecReturnData as String: true]
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return "" }
        return String(decoding: d, as: UTF8.self)
    }
    static func set(_ token: String) {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
        SecItemDelete(q as CFDictionary)
        guard !token.isEmpty else { return }
        var add = q
        add[kSecValueData as String] = Data(token.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        SecItemAdd(add as CFDictionary, nil)
    }
}

/// App state, the iOS counterpart of boss/…/Store.kt: settings, the cached queue and the GitHub writes.
@MainActor
final class AppModel: ObservableObject {
    private let defaults: UserDefaults
    @Published var repo: String
    @Published var token: String
    @Published var demo: Bool
    @Published var me: String
    @Published var filter: Set<String> { didSet { defaults.set(Array(filter), forKey: "filter") } }
    @Published var showEveryone: Bool { didSet { defaults.set(showEveryone, forKey: "showEveryone") } }
    @Published var issues: [Issue] = []
    @Published var completed: [Issue] = []
    @Published var loading = false
    @Published var error: String?
    @Published var lastSync: Date?
    @Published private(set) var dailyReminder = false
    @Published private(set) var newDecisionAlerts = false
    @Published private(set) var reminderMinutes = 9 * 60
    var reminderTime: Date {
        Calendar.current.date(bySettingHour: reminderMinutes / 60, minute: reminderMinutes % 60, second: 0, of: Date()) ?? Date()
    }
    @Published private(set) var notificationError: String?
    @Published private(set) var updatingNotifications = false
    var canNotify: Bool { configured && !demo && defaults === UserDefaults.standard }
    private var pendingDecisions = DecisionAlertBaseline()
    private var taskRepos: [String: TaskRepo] = [:]
    private var workspaceGeneration = UUID()
    private static let workspaceCacheKeys = ["issues", "taskRepos", "me", "filter", "showEveryone",
                                             "dailyReminder", "newDecisionAlerts", "reminderMinutes", "pendingDecisions"]

    init(defaults: UserDefaults = .standard, demo forceDemo: Bool = false) {
        self.defaults = defaults
        repo = defaults.string(forKey: "repo") ?? ""
        token = forceDemo || defaults !== UserDefaults.standard ? "" : Keychain.get()
        demo = forceDemo || defaults.bool(forKey: "demo")
        me = defaults.string(forKey: "me") ?? ""
        filter = Set(defaults.stringArray(forKey: "filter") ?? [])
        showEveryone = defaults.bool(forKey: "showEveryone")
        if demo { DemoBackend.shared.reset() }
        if !demo && !repo.isEmpty && !token.isEmpty {
            dailyReminder = defaults.bool(forKey: "dailyReminder")
            newDecisionAlerts = defaults.bool(forKey: "newDecisionAlerts")
            reminderMinutes = defaults.object(forKey: "reminderMinutes") as? Int ?? 9 * 60
            if let data = defaults.data(forKey: "pendingDecisions") {
                pendingDecisions = (try? JSONDecoder().decode(DecisionAlertBaseline.self, from: data)) ?? DecisionAlertBaseline()
            }
            if let data = defaults.data(forKey: "taskRepos") {
                taskRepos = (try? JSONDecoder().decode([String: TaskRepo].self, from: data)) ?? [:]
            }
            issues = cachedIssues
        }
    }

    private var cachedIssues: [Issue] {
        guard let data = defaults.data(forKey: "issues"),
              let cached = try? JSONDecoder().decode([Issue].self, from: data) else { return [] }
        return cached.filter { $0.repo.isEmpty || $0.requiresAssignee != nil }
    }

    var configured: Bool { demo || (!repo.isEmpty && !token.isEmpty) }

    var sources: [TaskSource] {
        if demo { return [DemoRepo(repo: DemoBackend.home), DemoRepo(repo: DemoBackend.site, alias: "site")] }
        return [GitHubRepo(token: token, repo: repo)] + taskRepos.sorted { $0.key < $1.key }
            .filter { $0.value.repo.caseInsensitiveCompare(repo) != .orderedSame }
            .map { GitHubRepo(token: token, repo: $0.value.repo, tag: $0.value.repo, alias: $0.key, requiresAssignee: $0.value.requiresAssignee) }
    }

    func source(for issue: Issue) throws -> TaskSource { try source(repo: issue.repo) }
    func source(repo tag: String) throws -> TaskSource {
        let all = sources
        if tag.isEmpty { return all[0] }
        guard let src = all.first(where: { $0.repo == tag }) else {
            throw GitHubError(code: 404, message: "\(tag) is no longer a task repo in repos.yaml")
        }
        return src
    }

    func save(repo: String, token: String) {
        let normalizedRepo = repo.trimmed.replacing(/^https:\/\/github\.com\//, with: "").replacing(/\.git$|\/$/, with: "")
        let normalizedToken = token.trimmed
        guard demo || self.repo.caseInsensitiveCompare(normalizedRepo) != .orderedSame || self.token != normalizedToken else { return }
        resetWorkspace()
        self.repo = normalizedRepo
        self.token = normalizedToken
        demo = false
        defaults.set(self.repo, forKey: "repo")
        defaults.set(false, forKey: "demo")
        if defaults === UserDefaults.standard { Keychain.set(self.token) }
    }

    func useDemo() {
        resetWorkspace()
        DemoBackend.shared.reset()
        demo = true
        defaults.set(true, forKey: "demo")
    }

    func signOut() {
        resetWorkspace()
        demo = false; token = ""; repo = ""
        defaults.set(false, forKey: "demo"); defaults.set("", forKey: "repo")
        if defaults === UserDefaults.standard { Keychain.set("") }
    }

    private func resetWorkspace() {
        workspaceGeneration = UUID()
        issues = []; completed = []; taskRepos = [:]
        filter = []; showEveryone = false; me = ""
        loading = false; error = nil; lastSync = nil
        dailyReminder = false; newDecisionAlerts = false; reminderMinutes = 9 * 60
        pendingDecisions = DecisionAlertBaseline(); notificationError = nil; updatingNotifications = false
        Self.workspaceCacheKeys.forEach { defaults.removeObject(forKey: $0) }
        if defaults === UserDefaults.standard {
            DecisionSnapshotStore.clear()
            WidgetCenter.shared.reloadAllTimelines()
            InboxNotifications.center.removeAllPendingNotificationRequests()
            InboxNotifications.center.removeAllDeliveredNotifications()
            BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: InboxNotifications.backgroundID)
        }
    }

    private func authorizeNotifications() async -> Bool {
        do {
            return try await InboxNotifications.center.requestAuthorization(options: [.alert, .sound])
        } catch { return false }
    }

    func updateDailyReminder(enabled: Bool, time: Date) async {
        guard canNotify, !updatingNotifications else { return }
        let generation = workspaceGeneration
        let calendar = Calendar.current
        guard let schedule = DailyReminderTime(hour: calendar.component(.hour, from: time),
                                               minute: calendar.component(.minute, from: time)) else { return }
        updatingNotifications = true
        defer { if generation == workspaceGeneration { updatingNotifications = false } }
        notificationError = nil
        if enabled {
            let allowed = await authorizeNotifications()
            guard generation == workspaceGeneration else { return }
            guard allowed else {
                notificationError = "Notifications are unavailable. Allow Boss notifications in iPhone Settings."
                InboxNotifications.center.removePendingNotificationRequests(withIdentifiers: [InboxNotifications.dailyID])
                dailyReminder = false
                defaults.set(false, forKey: "dailyReminder")
                return
            }
            let request = UNNotificationRequest(identifier: InboxNotifications.dailyID,
                content: InboxNotifications.content("Check your Brain inbox."), trigger: schedule.trigger)
            do {
                try await InboxNotifications.center.add(request)
            } catch {
                if generation == workspaceGeneration { notificationError = "Couldn't schedule the daily reminder." }
                return
            }
            guard generation == workspaceGeneration else {
                if !dailyReminder { InboxNotifications.center.removePendingNotificationRequests(withIdentifiers: [request.identifier]) }
                return
            }
        } else {
            InboxNotifications.center.removePendingNotificationRequests(withIdentifiers: [InboxNotifications.dailyID])
            InboxNotifications.center.removeDeliveredNotifications(withIdentifiers: [InboxNotifications.dailyID])
        }
        dailyReminder = enabled
        reminderMinutes = schedule.hour * 60 + schedule.minute
        defaults.set(enabled, forKey: "dailyReminder")
        defaults.set(reminderMinutes, forKey: "reminderMinutes")
    }

    func updateNewDecisionAlerts(_ enabled: Bool) async {
        guard canNotify, !updatingNotifications else { return }
        let generation = workspaceGeneration
        updatingNotifications = true
        defer { if generation == workspaceGeneration { updatingNotifications = false } }
        notificationError = nil
        if enabled {
            let allowed = await authorizeNotifications()
            guard generation == workspaceGeneration else { return }
            guard allowed else {
                notificationError = "Notifications are unavailable. Allow Boss notifications in iPhone Settings."
                return
            }
        }
        newDecisionAlerts = enabled
        defaults.set(enabled, forKey: "newDecisionAlerts")
        if enabled {
            InboxNotifications.scheduleBackgroundRefresh()
            await refresh()
        } else {
            pendingDecisions = DecisionAlertBaseline()
            defaults.removeObject(forKey: "pendingDecisions")
            await clearDecisionAlerts(generation: generation)
        }
    }

    private func clearDecisionAlerts(generation: UUID) async {
        let center = InboxNotifications.center
        let pending = await center.pendingNotificationRequests()
        let delivered = await center.deliveredNotifications()
        guard generation == workspaceGeneration, !newDecisionAlerts else { return }
        center.removePendingNotificationRequests(withIdentifiers: pending.map(\.identifier).filter { $0.hasPrefix("boss-decision-") })
        center.removeDeliveredNotifications(withIdentifiers: delivered.map(\.request.identifier).filter { $0.hasPrefix("boss-decision-") })
    }

    func scheduleInboxRefresh() {
        if canNotify { InboxNotifications.scheduleBackgroundRefresh() }
    }

    private func publishDecisions(_ scanned: [String: Set<PendingDecision>], activeRepos: Set<String>, generation: UUID) async {
        guard !Task.isCancelled, generation == workspaceGeneration, newDecisionAlerts else { return }
        let count = pendingDecisions.update(scanned: scanned, activeRepos: activeRepos)
        defaults.set(try? JSONEncoder().encode(pendingDecisions), forKey: "pendingDecisions")
        guard count > 0 else { return }
        let id = "boss-decision-\(UUID().uuidString)"
        let message = count == 1 ? "A new decision is waiting." : "\(count) new decisions are waiting."
        let request = UNNotificationRequest(identifier: id, content: InboxNotifications.content(message), trigger: nil)
        try? await InboxNotifications.center.add(request)
        if generation != workspaceGeneration || !newDecisionAlerts {
            InboxNotifications.center.removePendingNotificationRequests(withIdentifiers: [id])
            InboxNotifications.center.removeDeliveredNotifications(withIdentifiers: [id])
        }
    }

    /// Reads workspace.yaml and repos.yaml from home, then every task repo's open issues and claims.
    func refresh(background: Bool = false) async {
        guard configured, !loading else { return }
        let generation = workspaceGeneration
        let isDemo = demo
        let trackDecisions = newDecisionAlerts && canNotify
        let home = GitHubRepo(token: token, repo: repo)
        var owner = me
        var registry = taskRepos
        loading = true
        defer { if generation == workspaceGeneration { loading = false } }
        do {
            var failures: [String] = []
            if !isDemo {
                do {
                    owner = try await home.workspaceOwner(cached: owner)
                } catch {
                    failures.append("workspace.yaml: \(describe(error))")
                }
                do {
                    registry = taskReposOf(try await home.file("repos.yaml").text)
                } catch let e as GitHubError where e.code == 404 && registry.isEmpty {
                } catch {
                    failures.append("repos.yaml: \(describe(error))")
                }
            } else { owner = DemoBackend.me }
            try Task.checkCancellation()
            guard generation == workspaceGeneration else { return }
            me = owner
            taskRepos = registry
            let activeSources = sources
            var open: [Issue] = [], done: [Issue] = []
            var unloadedTaskRepos = Set(activeSources.dropFirst().map { $0.repo.lowercased() })
            var scanned: [String: Set<PendingDecision>] = [:]
            let previous = Dictionary(issues.map { ($0.key, $0) }, uniquingKeysWith: { first, _ in first })
            for (i, src) in activeSources.enumerated() {
                do {
                    try Task.checkCancellation()
                    guard generation == workspaceGeneration else { return }
                    var list = try await src.openIssues()
                    var pending: Set<PendingDecision> = []
                    var completeDecisionScan = true
                    let claims = background ? [:] : (try? await src.claims(Set(list.map(\.number)))) ?? [:]
                    for j in list.indices {
                        try Task.checkCancellation()
                        guard generation == workspaceGeneration else { return }
                        let cached = previous[list[j].key]
                        list[j].claim = (background ? cached?.claim : claims[list[j].number]) ?? ""
                        if list[j].status == "input-needed" && list[j].belongsTo(owner) {
                            if cached?.updatedAt == list[j].updatedAt, let wait = cached?.waitingSince, !wait.isEmpty {
                                list[j].waitingSince = wait
                            } else {
                                list[j].waitingSince = try? await src.waitingSince(list[j].number)
                            }
                            if trackDecisions {
                                do {
                                    let thread = try await src.comments(list[j].number)
                                    if let decision = PendingDecision(issue: list[j], comments: thread) { pending.insert(decision) }
                                } catch { completeDecisionScan = false }
                            }
                        }
                    }
                    if trackDecisions && completeDecisionScan { scanned[src.repo.lowercased()] = pending }
                    open += list
                    unloadedTaskRepos.remove(src.repo.lowercased())
                    if !background { done += (try? await src.completedIssues()) ?? [] }
                } catch {
                    if i == 0 { throw error }
                    failures.append("\(src.repo): \(describe(error))")
                }
            }
            try Task.checkCancellation()
            guard generation == workspaceGeneration else { return }
            issues = open
            if !background { completed = done.sorted { $0.updatedAt > $1.updatedAt } }
            error = failures.isEmpty ? nil : "Skipped " + failures.joined(separator: "; ")
            lastSync = Date()
            if !isDemo {
                let cached = unloadedTaskRepos.isEmpty ? [] : cachedIssues
                let snapshotRefresh = InboxSnapshotRefresh(open: open, cached: cached, failedRepos: unloadedTaskRepos)
                defaults.set(try? JSONEncoder().encode(snapshotRefresh.issues), forKey: "issues")
                defaults.set(try? JSONEncoder().encode(registry), forKey: "taskRepos")
                defaults.set(owner, forKey: "me")
                if defaults === UserDefaults.standard, let lastSync,
                   let snapshot = snapshotRefresh.snapshot(owner: owner, refreshedAt: lastSync, previous: DecisionSnapshotStore.read()) {
                    DecisionSnapshotStore.write(snapshot)
                    WidgetCenter.shared.reloadAllTimelines()
                }
                if trackDecisions {
                    await publishDecisions(scanned, activeRepos: Set(activeSources.map { $0.repo.lowercased() }), generation: generation)
                }
            }
        } catch {
            guard generation == workspaceGeneration, !Task.isCancelled else { return }
            self.error = "Couldn't refresh: \(describe(error))"
        }
    }

    /// Every issue in every task repo, for search.
    func allIssues() async throws -> [Issue] {
        var out: [Issue] = []
        for (i, src) in sources.enumerated() {
            do { out += try await src.allIssues() } catch { if i == 0 { throw error } }
        }
        return out
    }

    func load(_ key: String) async throws -> (Issue, [Comment]) {
        let (tag, n) = splitKey(key)
        let src = try source(repo: tag)
        async let i = src.issue(n)
        async let c = src.comments(n)
        var issue = try await i
        issue.claim = issues.first { $0.key == key }?.claim ?? ""
        return (issue, try await c)
    }

    func answer(_ issue: Issue, card: Card, choice: String?, note: String) async throws {
        try await (try source(for: issue)).comment(issue.number, body: answerComment(card.question, choice: choice, note: note))
        try await (try source(for: issue)).setStatus(issue, "ready", waitingOn: nil, checkAfter: nil)
        await refresh()
    }

    func ask(_ issue: Issue, card: Card, text: String) async throws {
        try await (try source(for: issue)).comment(issue.number, body: questionComment(card.question, text))
        try await (try source(for: issue)).setStatus(issue, "ready", waitingOn: nil, checkAfter: nil)
        await refresh()
    }

    func move(_ issue: Issue, to status: String, waitingOn: String?, checkAfter: String?) async throws {
        try await (try source(for: issue)).setStatus(issue, status, waitingOn: waitingOn, checkAfter: checkAfter)
        await refresh()
    }
}

struct InboxSnapshotRefresh {
    let issues: [Issue]
    private let isPartial: Bool

    init(open: [Issue], cached: [Issue], failedRepos: Set<String>) {
        issues = open + cached.filter { failedRepos.contains($0.repo.lowercased()) }
        isPartial = !failedRepos.isEmpty
    }

    func snapshot(owner: String, refreshedAt: Date, previous: @autoclosure () -> DecisionSnapshot?) -> DecisionSnapshot? {
        guard let updatedAt = isPartial ? previous()?.updatedAt : refreshedAt else { return nil }
        let decisions = issues.filter { $0.status == "input-needed" && $0.belongsTo(owner) }
        let oldest = decisions.compactMap { parseDate($0.decisionDate) }.min()
        return DecisionSnapshot(count: decisions.count, oldestWaitingSince: oldest, updatedAt: updatedAt)
    }
}
