import AppKit

// Menu-bar-only app: `.accessory` keeps it out of the Dock and the
// Cmd-Tab switcher even when run as a bare SwiftPM executable (no
// Info.plist / LSUIElement needed for that). The bundled .app also sets
// LSUIElement — see App/Info.plist.
let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
