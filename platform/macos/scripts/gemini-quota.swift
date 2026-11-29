import AppKit
import SwiftUI

// Build: swiftc platform/macos/scripts/gemini-quota.swift -o /tmp/gemini-quota
// Run: /tmp/gemini-quota; stop with Ctrl-C.
// Requires Antigravity CLI (agy) on PATH, authenticated once in its own terminal UI.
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

func readQuota() throws -> [QuotaReport.Bucket] {
    let process = Process()
    let output = Pipe()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    process.arguments = ["agy", "-p", "/usage", "--output-format", "json", "--print-timeout", "20s"]
    process.standardInput = FileHandle.nullDevice
    process.standardOutput = output
    process.standardError = FileHandle.standardError
    process.currentDirectoryURL = FileManager.default.temporaryDirectory
    try process.run()
    // Drain stdout before waiting, so a full pipe cannot deadlock the child.
    let data = output.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else {
        let message = process.terminationStatus == 127
            ? "agy not found; install Antigravity CLI and sign in"
            : "Quota request failed; check agy authentication and terminal output"
        throw NSError(domain: "GeminiQuota", code: Int(process.terminationStatus),
                      userInfo: [NSLocalizedDescriptionKey: message])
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
    @Published var buckets: [QuotaReport.Bucket] = []
    @Published var status = "Loading…"
    @Published var failed = false

    func refresh() async {
        while !Task.isCancelled {
            do {
                buckets = try await Task.detached { try readQuota() }.value
                failed = false
                status = buckets.isEmpty ? "No quota" : ""
            } catch {
                failed = true
                status = "Unavailable"
                FileHandle.standardError.write(Data("\(error)\n".utf8))
            }
            do { try await Task.sleep(for: .seconds(60)) } catch { break }
        }
    }
}

struct QuotaBar: View {
    @StateObject private var model = QuotaModel()
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        TimelineView(.periodic(from: .now, by: 60)) { context in
            HStack(spacing: 10) {
                if model.buckets.isEmpty {
                    Text(model.status)
                } else {
                    quota("W", id: "gemini-weekly", color: .blue, now: context.date)
                    quota("5h", id: "gemini-5h", color: .teal, now: context.date)
                    if model.failed {
                        Text("!").foregroundStyle(.orange)
                    }
                }
            }
        }
        .font(.system(size: 11))
        .foregroundStyle(.primary)
        .lineLimit(1)
        .padding(.horizontal, 4)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .shadow(color: colorScheme == .dark ? .black.opacity(0.8) : .white.opacity(0.8),
                radius: 0.5, y: 0.5)
        .task { await model.refresh() }
    }

    private func quota(_ title: String, id: String, color: Color, now: Date) -> some View {
        let bucket = model.buckets.first { $0.id == id }
        let usedFraction = bucket?.fraction.map { 1 - $0 }
        let tint = (usedFraction ?? 0) >= 0.8 ? Color.orange : color
        return HStack(spacing: 5) {
            ZStack {
                Circle().stroke(tint.opacity(0.18), lineWidth: 2)
                if let usedFraction, usedFraction > 0 {
                    Circle().trim(from: 0, to: usedFraction)
                        .stroke(tint, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                }
            }
            .frame(width: 16, height: 16)
            VStack(alignment: .leading, spacing: 0) {
                HStack(alignment: .firstTextBaseline, spacing: 3) {
                    Text(title).font(.system(size: 9, weight: .semibold))
                    Text(usedFraction.map { String(format: "%.0f%%", $0 * 100) } ?? "—")
                        .font(.system(size: 11, weight: .semibold)).monospacedDigit()
                }
                Text(bucket?.resetIn(at: now) ?? "—")
                    .font(.system(size: 9)).monospacedDigit()
                    .foregroundStyle(.primary.opacity(0.8))
            }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
guard let screen = NSScreen.main else { fatalError("No screen available") }
let frame = NSRect(x: screen.visibleFrame.maxX - 172 - 6, y: screen.visibleFrame.maxY - 24 - 6,
                   width: 172, height: 24)
let panel = NSPanel(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel],
                    backing: .buffered, defer: false)
panel.level = .floating
panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
panel.isOpaque = false
panel.backgroundColor = .clear
panel.hasShadow = false
panel.hidesOnDeactivate = false
panel.ignoresMouseEvents = true
panel.contentView = NSHostingView(rootView: QuotaBar())
panel.orderFrontRegardless()
app.run()
