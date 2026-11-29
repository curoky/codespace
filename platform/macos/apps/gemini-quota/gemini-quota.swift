import AppKit
import SwiftUI

// Build from repository root: task gemini-quota:build
// Open dist/Gemini Quota.app; use the menu bar for Show/Hide and Quit.
// Requires ~/.local/bin/agy, authenticated once in its own terminal UI.
// CLI contract: https://antigravity.google/docs/cli/commands/usage
// Typography references: https://github.com/steipete/CodexBar and https://github.com/exelban/stats
struct QuotaReport: Decodable {
    let status: String
    let command: Command?
    struct Command: Decodable {
        let name: String
        let data: Summary
    }
    struct Summary: Decodable {
        let groups: [Group]
    }
    struct Group: Decodable {
        let buckets: [Bucket]
    }
    struct Bucket: Decodable {
        let id: String
        let remainingFraction: Double?
        let resetTime: String?
        let disabled: Bool?

        var fraction: Double? {
            guard disabled != true, let value = remainingFraction,
                  value.isFinite, (0...1).contains(value) else { return nil }
            return value
        }

        func resetIn(at now: Date) -> String {
            guard fraction != nil, let resetTime,
                  let reset = try? Date.ISO8601FormatStyle(includingFractionalSeconds: resetTime.contains("."))
                    .parse(resetTime) else { return "—" }
            let minutes = Int(ceil(reset.timeIntervalSince(now) / 60))
            guard minutes > 0 else { return "now" }
            let hours = minutes / 60
            if hours >= 24 { return "\(hours / 24)d \(hours % 24)h" }
            if hours > 0 { return "\(hours)h \(minutes % 60)m" }
            return "\(minutes)m"
        }
    }
}

@MainActor
func readQuota() async throws -> [QuotaReport.Bucket] {
    try Task.checkCancellation()
    let process = Process()
    let output = Pipe()
    process.executableURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/agy")
    process.arguments = ["-p", "/usage", "--output-format", "json", "--print-timeout", "20s"]
    process.standardInput = FileHandle.nullDevice
    process.standardOutput = output
    process.standardError = FileHandle.standardError
    process.currentDirectoryURL = FileManager.default.temporaryDirectory
    try process.run()
    let data = await withTaskCancellationHandler {
        await Task.detached {
            // Drain stdout before waiting, so a full pipe cannot deadlock the child.
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            return data
        }.value
    } onCancel: {
        if process.isRunning { process.terminate() }
    }
    try Task.checkCancellation()
    guard process.terminationStatus == 0 else {
        throw NSError(domain: "GeminiQuota", code: Int(process.terminationStatus),
                      userInfo: [NSLocalizedDescriptionKey: "Quota request failed; check agy authentication"])
    }
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let report = try decoder.decode(QuotaReport.self, from: data)
    guard report.status == "SUCCESS", let command = report.command, command.name == "usage" else {
        throw NSError(domain: "GeminiQuota", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "Invalid quota report; check Antigravity CLI"])
    }
    return command.data.groups.flatMap(\.buckets).filter { ["gemini-weekly", "gemini-5h"].contains($0.id) }
}

@MainActor
final class QuotaModel: ObservableObject {
    @Published var buckets: [QuotaReport.Bucket]?
    @Published var error: Error?

    var status: String {
        if error != nil { return "Unavailable" }
        return buckets == nil ? "Loading…" : "No quota"
    }

    func refresh() async {
        while !Task.isCancelled {
            do {
                let latest = try await readQuota()
                try Task.checkCancellation()
                buckets = latest
                error = nil
            } catch {
                guard !Task.isCancelled else { return }
                self.error = error
                FileHandle.standardError.write(Data("\(error)\n".utf8))
            }
            do { try await Task.sleep(for: .seconds(60)) } catch { break }
        }
    }
}

private extension View {
    func quotaText() -> some View {
        // Two tight shadows outline text without adding a background to the panel.
        foregroundStyle(.white)
            .shadow(color: .black, radius: 0.4)
            .shadow(color: .black, radius: 0.4)
    }
}

struct QuotaBar: View {
    @ObservedObject var model: QuotaModel

    var body: some View {
        TimelineView(.periodic(from: .now, by: 60)) { context in
            if let buckets = model.buckets, !buckets.isEmpty {
                HStack(spacing: 10) {
                    quota("W", id: "gemini-weekly", now: context.date)
                    quota("5h", id: "gemini-5h", now: context.date)
                }
                .overlay {
                    if model.error != nil {
                        Text("!").font(.system(size: 9, weight: .bold))
                            .foregroundStyle(.orange).shadow(color: .black, radius: 0.5)
                    }
                }
            } else {
                Text(model.status).quotaText()
            }
        }
        .font(.system(size: 11))
        .lineLimit(1)
        .padding(.horizontal, 4)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func quotaColor(_ fraction: Double?) -> Color {
        guard let fraction else { return .gray }
        let green = Color(red: 46.0 / 255, green: 139.0 / 255, blue: 87.0 / 255)
        if fraction >= 0.5 { return green }
        let amber = Color(red: 1, green: 0.72, blue: 0.08)
        if fraction >= 0.2 {
            return amber.mix(with: green, by: (fraction - 0.2) / 0.3)
        }
        return Color(red: 0.95, green: 0.28, blue: 0.30).mix(with: amber, by: fraction / 0.2)
    }

    private func quota(_ title: String, id: String, now: Date) -> some View {
        let bucket = model.buckets?.first { $0.id == id }
        let remainingFraction = bucket?.fraction
        let tint = quotaColor(remainingFraction)
        let strokeWidth: CGFloat = 3.5
        return HStack(spacing: 5) {
            ZStack {
                Circle().inset(by: strokeWidth / 2).stroke(tint.opacity(0.18), lineWidth: strokeWidth)
                if let remainingFraction, remainingFraction > 0 {
                    Circle().inset(by: strokeWidth / 2).trim(from: 0, to: remainingFraction)
                        .stroke(tint, style: StrokeStyle(lineWidth: strokeWidth, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                }
                Text(remainingFraction.map { String(format: "%.0f%%", $0 * 100) } ?? "—")
                    .font(.system(size: 9, weight: .semibold, design: .rounded))
                    .monospacedDigit().minimumScaleFactor(0.6)
                    .frame(width: 17).quotaText()
            }
            .frame(width: 26, height: 26)
            VStack(alignment: .leading, spacing: 0) {
                Text(title).font(.system(size: 9, weight: .semibold))
                Text(bucket?.resetIn(at: now) ?? "—")
                    .font(.system(size: 9)).monospacedDigit()
            }
            .quotaText()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

final class QuotaPanel: NSPanel {
    override func sendEvent(_ event: NSEvent) {
        if event.type == .leftMouseDown {
            performDrag(with: event)
        } else {
            super.sendEvent(event)
        }
    }
}

@MainActor
final class QuotaAppDelegate: NSObject, NSApplicationDelegate {
    private let model = QuotaModel()
    private let panel = QuotaPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                                   backing: .buffered, defer: false)
    private let visibilityItem = NSMenuItem(title: "Hide", action: #selector(toggleVisibility), keyEquivalent: "")
    private var statusItem: NSStatusItem?
    private var refreshTask: Task<Void, Never>?
    private var isQuitting = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard let screen = NSScreen.main else { fatalError("No screen available") }
        let size = NSSize(width: 160, height: 28)
        panel.setFrame(NSRect(x: screen.visibleFrame.maxX - size.width - 6,
                              y: screen.visibleFrame.maxY - size.height - 6,
                              width: size.width, height: size.height), display: false)
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.contentView = NSHostingView(rootView: QuotaBar(model: model))

        let menu = NSMenu()
        visibilityItem.target = self
        menu.addItem(visibilityItem)
        menu.addItem(.separator())
        let quitItem = NSMenuItem(title: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        quitItem.target = NSApplication.shared
        menu.addItem(quitItem)
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "gauge.with.dots.needle.50percent",
                                    accessibilityDescription: "Gemini Quota")
        item.button?.toolTip = "Gemini Quota"
        item.menu = menu
        statusItem = item
        showPanel()
        refreshTask = Task { await model.refresh() }
    }

    private func showPanel() {
        panel.orderFrontRegardless()
        visibilityItem.title = "Hide"
    }

    @objc private func toggleVisibility() {
        if panel.isVisible {
            panel.orderOut(nil)
            visibilityItem.title = "Show"
        } else {
            showPanel()
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showPanel()
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard !isQuitting else { return .terminateLater }
        isQuitting = true
        refreshTask?.cancel()
        Task {
            await refreshTask?.value
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
}

let app = NSApplication.shared
let delegate = QuotaAppDelegate()
app.setActivationPolicy(.accessory)
app.delegate = delegate
app.run()
