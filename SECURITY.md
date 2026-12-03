# Security

Exhibit Dock handles private email that may become evidence. Please report a
vulnerability privately through GitHub's "Report a vulnerability" (Security tab), not in a
public issue.

What the app does to protect your data:

- It serves `127.0.0.1` only: nothing on your network can reach it. Every write needs the
  app's own request header and an allowed Origin, so a web page open in your browser
  cannot drive it.
- Gmail access is read-only (`gmail.readonly`); a grant without that scope is refused.
- The app does **not** encrypt its data itself. Collected mail, the Gmail refresh token
  and built folders are stored as plain files in its data folder
  (`~/Library/Application Support/Exhibit Dock/`, readable only by your user account).
  Protect them with FileVault (System Settings > Privacy & Security), and keep that folder
  out of shared or synced locations.
- Nothing is sent anywhere except to Google, to read the mailbox you connect, and, only
  if you set one up and turn it on for a matter, to the AI provider you chose. Its API key
  is kept in `ai_settings.json` in the data folder (mode 0600) and never shown again.
