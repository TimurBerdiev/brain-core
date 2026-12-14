import XCTest
@testable import Boss

final class InboxTests: XCTestCase {
    private let issue = Issue(number: 3, title: "Private", body: "", labels: ["input-needed"],
                              state: "open", updatedAt: "2026-01-02T00:00:00Z", url: "")

    func testSnapshotEncoding() throws {
        let now = Date(timeIntervalSince1970: 1_000)
        let snapshot = DecisionSnapshot(count: 2, oldestWaitingSince: now.addingTimeInterval(-2_000), updatedAt: now)
        let encoded = try JSONEncoder().encode(snapshot)
        XCTAssertEqual(try JSONDecoder().decode(DecisionSnapshot.self, from: encoded), snapshot)
        let fields = try XCTUnwrap(JSONSerialization.jsonObject(with: encoded) as? [String: Any])
        XCTAssertEqual(Set(fields.keys), ["count", "oldestWaitingSince", "updatedAt"])
        XCTAssertEqual(snapshot.staleAt.timeIntervalSince(now), 3_600)
        let empty = DecisionSnapshot(count: 0, oldestWaitingSince: nil, updatedAt: now)
        XCTAssertEqual(try JSONDecoder().decode(DecisionSnapshot.self, from: JSONEncoder().encode(empty)), empty)
    }

    func testSnapshotKeepsCachedDecisionsUntilTheirRepoLoads() throws {
        var waiting = issue
        waiting.repo = "Team/Unavailable"
        waiting.requiresAssignee = true
        waiting.assignees = ["owner"]
        waiting.waitingSince = "2026-01-01T00:00:00Z"
        let oldest = try XCTUnwrap(waiting.waitingSince.flatMap(parseDate))
        var someoneElses = waiting
        someoneElses.number += 1
        someoneElses.assignees = ["other"]
        var removed = waiting
        removed.repo = "team/removed"
        let now = Date(timeIntervalSince1970: 1_770_000_000)
        let previous = DecisionSnapshot(count: 1, oldestWaitingSince: oldest, updatedAt: now)
        let failed = InboxSnapshotRefresh(open: [], cached: [waiting, someoneElses, issue, removed],
                                          failedRepos: ["team/unavailable"])
        XCTAssertEqual(failed.issues, [waiting, someoneElses])
        XCTAssertEqual(failed.snapshot(owner: "owner", refreshedAt: now, previous: previous),
                       DecisionSnapshot(count: 1, oldestWaitingSince: oldest, updatedAt: now))

        let cached = try JSONDecoder().decode([Issue].self, from: JSONEncoder().encode(failed.issues))
        let partial = InboxSnapshotRefresh(open: [issue], cached: cached, failedRepos: ["team/unavailable"])
        XCTAssertEqual(partial.snapshot(owner: "owner", refreshedAt: now, previous: previous),
                       DecisionSnapshot(count: 2, oldestWaitingSince: oldest, updatedAt: now))

        let recovered = InboxSnapshotRefresh(open: [issue], cached: partial.issues, failedRepos: [])
        XCTAssertEqual(recovered.issues, [issue])
        XCTAssertEqual(recovered.snapshot(owner: "owner", refreshedAt: now, previous: previous),
                       DecisionSnapshot(count: 1, oldestWaitingSince: parseDate(issue.updatedAt), updatedAt: now))
    }

    func testPartialRefreshDoesNotAdvanceWidgetStaleness() throws {
        let firstSync = Date(timeIntervalSince1970: 1_770_000_000)
        let complete = InboxSnapshotRefresh(open: [], cached: [], failedRepos: [])
        let partial = InboxSnapshotRefresh(open: [issue], cached: [], failedRepos: ["team/unavailable"])
        XCTAssertNil(partial.snapshot(owner: "owner", refreshedAt: firstSync, previous: nil))

        let full = try XCTUnwrap(complete.snapshot(owner: "owner", refreshedAt: firstSync, previous: nil))
        let nextSync = full.staleAt.addingTimeInterval(60)
        let updated = try XCTUnwrap(partial.snapshot(owner: "owner", refreshedAt: nextSync, previous: full))
        XCTAssertEqual(updated.count, 1)
        XCTAssertEqual(updated.updatedAt, firstSync)
        XCTAssertEqual(updated.staleAt, full.staleAt)

        let recovered = try XCTUnwrap(complete.snapshot(owner: "owner", refreshedAt: nextSync, previous: updated))
        XCTAssertEqual(recovered.updatedAt, nextSync)
        XCTAssertEqual(recovered.staleAt, nextSync.addingTimeInterval(3_600))
    }

    func testNewCardDiffAndBaseline() throws {
        let first = Comment(id: 101, author: "agent", body: CARD_MARK, createdAt: "2026-01-01T00:00:00Z", url: "")
        let next = Comment(id: 102, author: "agent", body: CARD_MARK, createdAt: "2026-01-02T00:00:00Z", url: "")
        let reply = Comment(id: 103, author: "user", body: ANSWER_MARK, createdAt: "2026-01-02T01:00:00Z", url: "")
        let old = try XCTUnwrap(PendingDecision(issue: issue, comments: [first]))
        let new = try XCTUnwrap(PendingDecision(issue: issue, comments: [first, next]))
        XCTAssertEqual(PendingDecision.newCount(previous: nil, current: [old]), 0)
        XCTAssertEqual(PendingDecision.newCount(previous: [old], current: [old]), 0)
        XCTAssertEqual(PendingDecision.newCount(previous: [old], current: [new]), 1)
        XCTAssertEqual(PendingDecision.newCount(previous: [new], current: []), 0)
        XCTAssertNil(PendingDecision(issue: issue, comments: [first, next, reply]))

        var waitingAgain = issue
        waitingAgain.waitingSince = "2026-01-03T00:00:00Z"
        let reopened = try XCTUnwrap(PendingDecision(issue: waitingAgain, comments: [first, next, reply]))
        XCTAssertNil(reopened.cardID)
        XCTAssertEqual(PendingDecision.newCount(previous: [new], current: [reopened]), 1)
    }

    func testAlertBaselineRetainsUnavailableReposAndAdvancesAccessibleRepos() throws {
        let oldCard = Comment(id: 101, author: "agent", body: CARD_MARK, createdAt: "", url: "")
        let nextCard = Comment(id: 102, author: "agent", body: CARD_MARK, createdAt: "", url: "")
        let old = try XCTUnwrap(PendingDecision(issue: issue, comments: [oldCard]))
        let new = try XCTUnwrap(PendingDecision(issue: issue, comments: [nextCard]))
        var baseline = DecisionAlertBaseline()
        let active: Set<String> = ["team/home", "team/shared", "team/unseen"]
        XCTAssertEqual(baseline.update(scanned: ["team/home": [old], "team/shared": [old]], activeRepos: active), 0)
        XCTAssertEqual(baseline.update(scanned: ["team/home": [new]], activeRepos: active), 1)
        let encoded = try JSONEncoder().encode(baseline)
        baseline = try JSONDecoder().decode(DecisionAlertBaseline.self, from: encoded)
        XCTAssertEqual(baseline.update(scanned: ["team/home": [new], "team/shared": [old], "team/unseen": [new]], activeRepos: active), 0)
        XCTAssertEqual(baseline.update(scanned: ["team/shared": [new]], activeRepos: active), 1)
    }

    func testDailyReminderTriggerUsesLocalWallTime() throws {
        let trigger = try XCTUnwrap(DailyReminderTime(hour: 7, minute: 35)).trigger
        XCTAssertTrue(trigger.repeats)
        XCTAssertEqual(trigger.dateComponents.hour, 7)
        XCTAssertEqual(trigger.dateComponents.minute, 35)
        XCTAssertNil(trigger.dateComponents.timeZone)
        XCTAssertNil(trigger.dateComponents.day)
        XCTAssertNil(DailyReminderTime(hour: 24, minute: 0))
        XCTAssertNil(DailyReminderTime(hour: 9, minute: 60))
    }

    func testWorkspaceWithoutGitHubLoginUsesSignedInAssignee() async throws {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [WorkspaceOwnerFixture.self]
        let session = URLSession(configuration: config)
        defer { session.invalidateAndCancel() }
        let home = GitHubRepo(token: "fixture-token", repo: "team/home", session: session)
        let owner = try await home.workspaceOwner(cached: "")
        var assignedIssue = issue
        assignedIssue.requiresAssignee = true
        assignedIssue.assignees = ["Signed-In"]
        XCTAssertEqual(owner, "signed-in")
        XCTAssertTrue(assignedIssue.belongsTo(owner))

        let configured = GitHubRepo(token: "fixture-token", repo: "team/configured", session: session)
        let explicitOwner = try await configured.workspaceOwner(cached: "signed-in")
        XCTAssertEqual(explicitOwner, "explicit-owner")
    }

    @MainActor
    func testSavingUnchangedCredentialsKeepsWorkspaceAndReminders() throws {
        let suite = "boss-save-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let model = AppModel(defaults: defaults)
        model.save(repo: "Team/Home", token: "fixture-token")
        model.issues = [issue]
        defaults.set(true, forKey: "dailyReminder")
        defaults.set(true, forKey: "newDecisionAlerts")
        defaults.set(455, forKey: "reminderMinutes")

        model.save(repo: " https://github.com/team/home.git ", token: " fixture-token ")
        XCTAssertEqual(model.issues.map(\.key), [issue.key])
        XCTAssertTrue(defaults.bool(forKey: "dailyReminder"))
        XCTAssertTrue(defaults.bool(forKey: "newDecisionAlerts"))
        XCTAssertEqual(defaults.integer(forKey: "reminderMinutes"), 455)

        model.save(repo: "Team/Home", token: "different-token")
        XCTAssertTrue(model.issues.isEmpty)
        for key in ["dailyReminder", "newDecisionAlerts", "reminderMinutes"] {
            XCTAssertNil(defaults.object(forKey: key))
        }
    }

    @MainActor
    func testSignOutClearsWorkspaceCache() throws {
        let suite = "boss-signout-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set("timur", forKey: "me")
        defaults.set(try JSONEncoder().encode([issue]), forKey: "issues")
        defaults.set(try JSONEncoder().encode(["shared": TaskRepo(repo: "team/shared", requiresAssignee: true)]), forKey: "taskRepos")
        let model = AppModel(defaults: defaults)
        model.issues = [issue]
        model.signOut()
        XCTAssertFalse(model.configured)
        XCTAssertTrue(model.issues.isEmpty)
        XCTAssertTrue(model.me.isEmpty)
        for key in ["issues", "taskRepos", "me"] { XCTAssertNil(defaults.object(forKey: key)) }
    }
}

private final class WorkspaceOwnerFixture: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let url = request.url else { return }
        let body: [String: String]
        let status: Int
        switch url.path {
        case "/repos/team/home/contents/workspace.yaml":
            body = ["content": Data("owner: Example\n".utf8).base64EncodedString()]
            status = 200
        case "/repos/team/configured/contents/workspace.yaml":
            body = ["content": Data("github: explicit-owner\n".utf8).base64EncodedString()]
            status = 200
        case "/user":
            body = ["login": "signed-in"]
            status = 200
        default:
            body = [:]
            status = 404
        }
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONEncoder().encode(body))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
