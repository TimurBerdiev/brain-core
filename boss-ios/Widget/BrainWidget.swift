import SwiftUI
import WidgetKit

struct InboxEntry: TimelineEntry {
    let date: Date
    let snapshot: DecisionSnapshot?
}

struct InboxTimeline: TimelineProvider {
    func placeholder(in context: Context) -> InboxEntry {
        let now = Date()
        return InboxEntry(date: now, snapshot: DecisionSnapshot(count: 2, oldestWaitingSince: now.addingTimeInterval(-3600), updatedAt: now))
    }

    func getSnapshot(in context: Context, completion: @escaping (InboxEntry) -> Void) {
        completion(context.isPreview ? placeholder(in: context) : InboxEntry(date: Date(), snapshot: DecisionSnapshotStore.read()))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<InboxEntry>) -> Void) {
        let now = Date()
        let snapshot = DecisionSnapshotStore.read()
        var entries = [InboxEntry(date: now, snapshot: snapshot)]
        if let snapshot, snapshot.staleAt > now {
            entries.append(InboxEntry(date: snapshot.staleAt, snapshot: snapshot))
        }
        completion(Timeline(entries: entries, policy: .never))
    }
}

struct InboxWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: InboxEntry

    var body: some View {
        Group {
            if let snapshot = entry.snapshot {
                if family == .accessoryInline {
                    Text(entry.date >= snapshot.staleAt ? "Boss: update needed" : "Boss: \(snapshot.count) waiting")
                } else if family == .accessoryCircular {
                    VStack(spacing: 0) {
                        Text(snapshot.count, format: .number).font(.title2.bold())
                        Text(entry.date >= snapshot.staleAt ? "Stale" : "Waiting").font(.system(size: 9))
                    }
                } else if family == .accessoryRectangular {
                    summary(snapshot)
                } else {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Brain inbox").font(.caption.bold())
                        Spacer(minLength: 0)
                        summary(snapshot)
                        Spacer(minLength: 0)
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }
            } else {
                Text(family == .accessoryCircular ? "Boss" : "Open Boss to sync inbox")
                    .font(.caption)
            }
        }
        .widgetURL(URL(string: "boss://inbox"))
        .containerBackground(.fill.tertiary, for: .widget)
    }

    private func summary(_ snapshot: DecisionSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(snapshot.count == 0 ? "No decisions waiting" : "\(snapshot.count) waiting").font(.headline)
            if let oldest = snapshot.oldestWaitingSince {
                Text("Oldest: \(oldest, style: .relative)").font(.caption)
            }
            if entry.date >= snapshot.staleAt {
                Text("Stale · updated \(snapshot.updatedAt, style: .time)").font(.caption2)
            } else {
                Text("Updated \(snapshot.updatedAt, style: .time)").font(.caption2)
            }
        }
        .lineLimit(1)
        .minimumScaleFactor(0.75)
    }
}

@main
struct BrainWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "BrainInbox", provider: InboxTimeline()) { entry in
            InboxWidgetView(entry: entry)
        }
        .configurationDisplayName("Brain inbox")
        .description("See how many decisions are waiting. Open Boss to review them.")
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryInline, .accessoryCircular, .accessoryRectangular])
    }
}
