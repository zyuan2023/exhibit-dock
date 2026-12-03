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

The handoff folder carries **no** Bates numbers (counsel stamps them after their own
privilege review) and never highlights, crops or annotates a page. When counsel is ready
to produce, the optional **Production** step builds the volume a receiving party loads:
Bates numbers on every page, Concordance `.dat` / Opticon `.opt` load files, page images
and text, parent and attachment families, redactions burned in, and a check run that
verifies the volume independently. Every email shows its
full date, exact time with time zone, and full addresses; a thread is one document, and a
message found in two mailboxes appears once.

Exhibit Dock is a tool, not legal advice. Your lawyer decides what is produced.

## Install

Exhibit Dock runs on Apple silicon Macs (M1 or later).

1. Download `Exhibit-Dock.dmg` from the
   [latest release](../../releases/latest), open it, and drag **Exhibit Dock** to
   **Applications**.
2. Open **Exhibit Dock** from Applications. The first time, macOS says *"Apple can't check
   app for malicious software"* (or *"cannot be opened"*), because the app is not yet
   signed and notarized with an Apple Developer ID. Click **Done** (not *Move to Trash*).
3. Choose Apple menu  > **System Settings** > **Privacy & Security**, scroll down to
   **Security**, and next to *"Exhibit Dock" was blocked to protect your Mac*, click
   **Open Anyway**. The button is there for about an hour after step 2.
4. Click **Open Anyway** again and enter your login password. From then on it opens
   with a double-click like any other app.

Prefer Terminal? After dragging it to Applications, this one command clears the download
flag instead of steps 2 to 4:

```bash
xattr -dr com.apple.quarantine "/Applications/Exhibit Dock.app"
```

Only do either for a copy you downloaded from this repository's Releases page. You can
also [build it yourself](#build-from-source) from the source.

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
