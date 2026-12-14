import Foundation

struct DecisionSnapshot: Codable, Equatable {
    let count: Int
    let oldestWaitingSince: Date?
    let updatedAt: Date

    var staleAt: Date { updatedAt.addingTimeInterval(60 * 60) }
}

enum DecisionSnapshotStore {
    private static var url: URL? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "BossAppGroup") as? String, !group.isEmpty else { return nil }
        return FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?
            .appendingPathComponent("decision-snapshot.json")
    }

    static func read() -> DecisionSnapshot? {
        guard let url, let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(DecisionSnapshot.self, from: data)
    }

    static func write(_ snapshot: DecisionSnapshot) {
        guard let url, let data = try? JSONEncoder().encode(snapshot) else { return }
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    static func clear() {
        if let url { try? FileManager.default.removeItem(at: url) }
    }
}
