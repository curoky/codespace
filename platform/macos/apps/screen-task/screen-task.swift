import AppKit
import OSLog

enum Trigger: String {
  case wake, unlock, both
}

let usage = "Usage: screen-task <wake|unlock|both> /absolute/executable [arguments...]\n"
let arguments = Array(CommandLine.arguments.dropFirst())
if arguments == ["--help"] {
  FileHandle.standardOutput.write(Data(usage.utf8))
  exit(0)
}
guard arguments.count >= 2, let trigger = Trigger(rawValue: arguments[0]),
  arguments[1].hasPrefix("/")
else {
  FileHandle.standardError.write(Data(usage.utf8))
  exit(2)
}

let logger = Logger(subsystem: "local.codespace.screen-task", category: "events")
var currentTask: Process?
var lastStart = -Double.infinity
var isStopping = false

let runCommand: @MainActor @Sendable () -> Void = {
  let now = ProcessInfo.processInfo.systemUptime
  guard !isStopping, currentTask?.isRunning != true,
    trigger != .both || now - lastStart >= 2
  else { return }

  let task = Process()
  task.executableURL = URL(fileURLWithPath: arguments[1])
  task.arguments = Array(arguments.dropFirst(2))
  task.standardInput = FileHandle.nullDevice
  task.terminationHandler = { process in
    if process.terminationReason == .uncaughtSignal || process.terminationStatus != 0 {
      logger.error("Command failed with status \(process.terminationStatus)")
    }
  }
  do {
    try task.run()
    currentTask = task
    lastStart = now
  } catch {
    logger.error("Skipped command: \(String(describing: error), privacy: .public)")
  }
}

let events: [(Trigger, NotificationCenter, Notification.Name)] = [
  (.wake, NSWorkspace.shared.notificationCenter, NSWorkspace.screensDidWakeNotification),
  // macOS does not document the unlock notification.
  (
    .unlock, DistributedNotificationCenter.default(),
    Notification.Name("com.apple.screenIsUnlocked")
  ),
]
let observers = events.filter { trigger == .both || trigger == $0.0 }
  .map { _, center, name in
    center.addObserver(forName: name, object: nil, queue: .main) { _ in
      MainActor.assumeIsolated { runCommand() }
    }
  }

let signalSources = [SIGINT, SIGTERM].map { number in
  signal(number, SIG_IGN)
  let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
  source.setEventHandler {
    MainActor.assumeIsolated {
      guard !isStopping else { return }
      isStopping = true
      if let task = currentTask, task.isRunning {
        task.terminate()
        DispatchQueue.global().asyncAfter(deadline: .now() + 5) {
          if task.isRunning { kill(task.processIdentifier, SIGKILL) }
        }
        task.waitUntilExit()
      }
      exit(0)
    }
  }
  source.resume()
  return source
}

logger.notice("Listening for \(trigger.rawValue, privacy: .public)")
RunLoop.main.run()
