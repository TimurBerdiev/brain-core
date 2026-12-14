# Boss for iPhone

The iOS version of [Boss](../boss/README.md): the same Brain Core task queue and decision cards, in SwiftUI.
Like the Android app it has no server: it reads and writes GitHub Issues directly with your own fine-grained token
(kept in the iOS Keychain), using the same rules (`Boss/Model.swift` mirrors `boss/…/Model.kt` and `scripts/task.py`,
and is checked against the shared cases in `tests/fixtures/`).

## What it does

- **Tasks**: the queue from your Brain repo and every task repo `repos.yaml` lists (`tasks: true` / `assigned`),
  grouped as For you (input-needed), Agents (ready, with the agent holding a fresh claim), On hold, Backlog and Completed.
  Workstream chips (tap: only → except → off), "Show everyone's tasks", pull to refresh.
- **Decision cards**: the latest unanswered `<!-- card -->` with its options (Yes / No when none), the recommended one starred,
  the evidence as markdown; send an answer (an option and/or a note) or ask a question instead. Both comment the way
  `task.sh answer` does and move the task to ready.
- **Move**: ready, on hold (Waiting on / Check after), backlog, done, dropped, as `task.sh set`.
- **Search** across every status, assignee and task repo: `#70`, `site#38` or words.
- **Sample tasks**: "Try with sample tasks" on the first screen shows the whole flow without a token; nothing is sent.

- **Brain inbox widget**: see the pending count, oldest wait, and last update without exposing titles or credentials. Add it from the Home Screen or Lock Screen widget gallery, then tap it to open Boss. The snapshot is marked stale after an hour; iOS controls when the widget redraws.
- **Local notifications**: in Settings, opt in to a daily reminder at a selected local time and/or alerts for new decisions Boss finds on refresh. The first successful alert scan establishes a baseline. Boss checks while in use and requests best-effort iOS background refresh. These are not push notifications and cannot promise delivery as soon as a decision arrives. Sign-out clears the widget snapshot and cancels notifications.

Not ported yet: the Activity, Runs and Usage tabs.

## Setup

Settings → your Brain repo (`owner/name`) and a fine-grained token covering it and its task repos, with
**Issues: read and write** and **Contents: read**.

## Build and test

Needs Xcode 16+ and [XcodeGen](https://github.com/yonaskolb/XcodeGen) (`brew install xcodegen`); the `.xcodeproj` is generated, not committed.

```bash
cd boss-ios
xcodegen generate
xcodebuild -project Boss.xcodeproj -scheme Boss -destination 'platform=iOS Simulator,name=iPhone 17' test
```

`BossTests` covers the task rules (the shared fixtures plus `ModelTests`); `BossUITests` drives the app on the sample tasks
(queue, filter, answering a card, asking instead, moving, search, first run) and keeps a screenshot of each main screen
in the test results.

## Installing on an iPhone

An iPhone runs only apps signed by an Apple developer team. Either:

1. **From Xcode (free Apple Account / Personal Team)**: sign in to Xcode. In your local copy of `project.yml`, set
   `DEVELOPMENT_TEAM` to your team ID, `BOSS_BUNDLE_ID` to a unique identifier, and `BOSS_APP_GROUP` to the
   matching registered group (for example `group.com.example.boss`). Generate the project again using `xcodegen generate`.
   Verify automatic signing and the same App Group in **both Boss and BossWidget** under Signing & Capabilities.
   Plug in the iPhone, enable [Developer Mode](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device)
   (Settings → Privacy & Security), and Run the Boss scheme. Verify the widget reads the snapshot on the real phone.
   Apple’s [Personal Team limits](https://developer.apple.com/help/account/basics/about-your-developer-account/)
   are 10 App IDs, 3 devices, and 3 installed apps per device; provisioning expires in seven days and you must rebuild and reinstall.
   The host and the extension have distinct IDs. The [iOS capability table](https://developer.apple.com/help/account/reference/supported-capabilities-ios/)
   lists App Groups and Background modes for free accounts, but not Push Notifications. No APNs entitlement is included.
2. **TestFlight (Apple Developer Program)**: create the app `dev.braincore.boss` in App Store Connect, then
   `xcodebuild archive` with `DEVELOPMENT_TEAM=<team id>` and upload it (Xcode Organizer → Distribute → TestFlight),
   and add yourself as a tester. `.github/workflows/boss-ios.yml` runs the tests on every PR touching `boss-ios/`.

Background refresh is system-scheduled even with Background App Refresh enabled. For no paid account and no weekly
re-signing, [Boss for the Home Screen](../boss-web/README.md) is the alternative. iOS 16.4+ supports [Web Push](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)
for that route without membership, but it requires separate implementation and does not provide a native widget.
