# Exhibit Dock

Turn the emails behind a dispute into a clean, Bates-ready handoff folder for your lawyer,
on your own Mac.

Exhibit Dock connects to Gmail **read-only**, collects the messages your searches find,
lets you decide what each one is (produce, privileged, needs redaction, not relevant), and
builds the folder counsel expects:

```
handoff_<date>/
  01_MASTER_NATIVES_DO_NOT_TOUCH/   the original .eml files and attachments, byte for byte
  02_BATES_READY_PDFs/              one PDF per document, in date order, attachments after
                                    their email: 2023-11-12_Sender_Short_Description.pdf
  Exhibit_Index.xlsx                Filename | Date | Document Type | Relevance / Privilege Flag
  HASHES.sha256                     a SHA-256 for every file
  COLLECTION_LOG.json               every search, when it ran and what it found
handoff_<date>_PRIVILEGED/          privileged documents, kept apart, downloaded on request
```

It does **not** stamp Bates numbers (your counsel's software does that after their own
privilege review) and never highlights, crops or annotates a page. Every email shows its
full date, exact time with time zone, and full addresses; a thread is one document, and a
message found in two mailboxes appears once.

Exhibit Dock is a tool, not legal advice. Your lawyer decides what is produced.

## Install

1. Download `Exhibit-Dock.dmg` from the latest release and drag **Exhibit Dock** to
   Applications.
2. The app is not signed with an Apple Developer ID yet: the first time, right-click it,
   choose **Open**, then **Open** again.

Everything stays on your Mac, in `~/Library/Application Support/Exhibit Dock/`. The app
listens on `127.0.0.1` only.

## Connect Gmail

Google requires each user of an app like this to bring their own OAuth client. It takes
about five minutes, once:

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project.
2. **APIs & Services → Library**: enable the **Gmail API**.
3. **APIs & Services → OAuth consent screen**: choose *External*, fill in the app name and
   your email, and add your own Gmail address under **Test users**. You can leave the app
   in *Testing*: only the test users you list can connect.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**, type
   **Desktop app**. Copy the client ID and client secret.
5. Save them as `~/Library/Application Support/Exhibit Dock/google_client.json`:

   ```json
   {"client_id": "....apps.googleusercontent.com", "client_secret": "..."}
   ```

6. Restart Exhibit Dock. On a matter's **Sources** page, **Connect Gmail** opens Google's
   sign-in in your browser; approve read-only access, and the account appears in the app.

Without a client, the built-in **demo mailbox** (invented people, invented mail) lets you
try every step.

## Your data

- Gmail access is read-only; a grant without the read-only scope is refused.
- The app does not encrypt its data folder itself: turn on FileVault, and see
  [SECURITY.md](SECURITY.md).
- Nothing is sent anywhere except to Google, to read the mailbox you connect.

## Build from source

Needs Python 3.12+ and Node 20+.

```bash
# run it in your browser while developing
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
(cd exhibit_dock/frontend && npm ci && npm run build)
.venv/bin/python -m exhibit_dock.backend.main          # http://127.0.0.1:8070

# tests
.venv/bin/python -m pytest exhibit_dock/tests
(cd exhibit_dock/frontend && npm test)

# the Mac app and .dmg (on a Mac)
mac/build_mac.sh
```

## License

MIT, see [LICENSE](LICENSE). The bundled Noto fonts are under the SIL Open Font License
([fonts/OFL.txt](fonts/OFL.txt)).
