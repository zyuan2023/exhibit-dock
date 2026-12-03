**Download `Exhibit-Dock.dmg` below** (Apple silicon Macs, M1 or later).

### Opening it the first time

This build is not yet signed and notarized with an Apple Developer ID, so macOS blocks the
first launch:

1. Open the `.dmg` and drag **Exhibit Dock** to **Applications**, then open it. When macOS
   says *"Apple can't check app for malicious software"*, click **Done**.
2. Apple menu  > **System Settings** > **Privacy & Security** > scroll to **Security** >
   next to *"Exhibit Dock" was blocked*, click **Open Anyway** (available for about an
   hour).
3. Click **Open Anyway** again and enter your login password. After that it opens normally.

Or, in Terminal: `xattr -dr com.apple.quarantine "/Applications/Exhibit Dock.app"`

Connecting Gmail needs your own Google OAuth client: see the README. The built-in demo
mailbox works without one.
