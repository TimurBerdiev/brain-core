import BackgroundTasks
import Foundation
import UIKit
import UserNotifications

final class NotificationDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .list, .sound]
    }
}

struct PendingDecision: Codable, Hashable {
    let issueKey: String
    let cardID: Int?
    let waitingSince: String

    init?(issue: Issue, comments: [Comment]) {
        guard issue.status == "input-needed" else { return nil }
        let latest = comments.last { $0.kind == "card" || $0.kind == "answer" || $0.kind == "question" }
        if let latest, latest.kind != "card" {
            guard let wait = issue.waitingSince.flatMap(parseDate),
                  let reply = parseDate(latest.createdAt), wait > reply else { return nil }
        }
        issueKey = issue.key
        cardID = latest?.kind == "card" ? latest?.id : nil
        waitingSince = cardID == nil ? issue.waitingSince ?? "" : ""
    }

    static func newCount(previous: Set<Self>?, current: Set<Self>) -> Int {
        guard let previous else { return 0 }
        return current.subtracting(previous).count
    }
}

struct DecisionAlertBaseline: Codable {
    private var byRepo: [String: Set<PendingDecision>] = [:]

    mutating func update(scanned: [String: Set<PendingDecision>], activeRepos: Set<String>) -> Int {
        byRepo = byRepo.filter { activeRepos.contains($0.key) }
        var count = 0
        for (repo, decisions) in scanned {
            count += PendingDecision.newCount(previous: byRepo.updateValue(decisions, forKey: repo), current: decisions)
        }
        return count
    }
}

struct DailyReminderTime {
    let hour: Int
    let minute: Int

    init?(hour: Int, minute: Int) {
        guard (0..<24).contains(hour), (0..<60).contains(minute) else { return nil }
        self.hour = hour
        self.minute = minute
    }

    var trigger: UNCalendarNotificationTrigger {
        UNCalendarNotificationTrigger(dateMatching: DateComponents(hour: hour, minute: minute), repeats: true)
    }
}

enum InboxNotifications {
    static let dailyID = "boss-daily"
    static var backgroundID: String {
        "\(Bundle.main.bundleIdentifier ?? "dev.braincore.boss").inbox-refresh"
    }
    static let center = UNUserNotificationCenter.current()

    static func scheduleBackgroundRefresh() {
        let request = BGAppRefreshTaskRequest(identifier: backgroundID)
        request.earliestBeginDate = Date().addingTimeInterval(30 * 60)
        try? BGTaskScheduler.shared.submit(request)
    }

    static func content(_ body: String) -> UNMutableNotificationContent {
        let content = UNMutableNotificationContent()
        content.title = "Brain inbox"
        content.body = body
        content.sound = .default
        return content
    }
}
