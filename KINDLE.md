# TLDR Kindle digest

A personalized Kindle companion to the existing newsletter service. It checks both
AI and Data editions, assesses every article, excludes ads and previously sent
links, and creates 3–5 ranked picks with the original TLDR summary, a specific
reason it matters, an action, and a link. Fewer picks are allowed when explained.
No full-article scraping is performed. Edition dates come from TLDR, not the run date.

Python handles retrieval, validation, EPUB creation, scheduling, and SMTP. The
signed-in Codex CLI handles only selection and relevance notes, using structured
JSON output. Pillow generates an edition-specific cover locally; the Docker image
includes Pillow and DejaVu fonts. No image-model calls are used for covers.

## Local preview

Requires Python 3.11+ and Codex CLI 0.160.0+ installed on the running machine.
Run commands from this repository's root:

```sh
cp kindle-digest.example.toml kindle-digest.local.toml
python3 -m pip install -r kindle_digest/requirements.txt
codex login
python3 -m kindle_digest preview
```

Sign in to Codex with your ChatGPT account once. `codex exec` reuses that login. A blank
`model` uses Codex's default model; set `model` explicitly to pin a preferred one.
User Codex config is ignored to keep personal MCP servers, plugins and hooks out
of this job. The CLI is forced to ChatGPT authentication; no API-key billing
fallback is enabled. Subscription limits still apply. An expired login or a limit
failure stops the run without sending mail.

Set `base_url` to the newsletter API's reachable HTTP address and port. The example
uses `http://localhost:5000` for a service running on the same machine. For Docker,
use a shared-network service name or the server's LAN IP instead of localhost.
The API provides only the latest available editions; this job does not assume
the entire historical SQLite archive is accessible through that endpoint.

Output is saved under `digest-output/<issue-id>/`:

- `digest.epub`: EPUB 3 with a dated cover, navigation, and adjustable text.
- `cover.png`: high-contrast cover art with edition dates and article count.
- `preview.html`: the same content in a browser-readable file.
- `digest.json`: source payload, complete assessments, and selected items.

Everything in that directory and `*.local` settings is excluded from Git and
the Docker build context. An unchanged prepared edition reuses its assessments
instead of spending Codex usage again.

The EPUB declares the raster cover with EPUB 3 `cover-image` metadata and the
legacy Kindle cover reference. Amazon controls the library thumbnail after
Send to Kindle conversion, so check the first new covered edition on your device.
Existing downloaded editions are not automatically resent or replaced when the
image is updated. For local development on Linux, install DejaVu Sans fonts;
macOS can also use its built-in Arial font.

## Gmail delivery

1. Enable Google 2-Step Verification and create an app password named “TLDR Kindle”.
   App passwords can be unavailable for some managed/protected accounts. Use
   <https://myaccount.google.com/apppasswords>.
2. Store the app password in `kindle-smtp-password.local` with file permissions
   restricted to your user (`chmod 600 kindle-smtp-password.local`). Do not use
   your ordinary Google password or commit the app password.
3. Set `smtp_username` and `sender_address` to your Gmail address, set
   `smtp_password_file = "kindle-smtp-password.local"`, and set `kindle_address`
   to the device's Send to Kindle address.
4. In Amazon's Content and Devices → Preferences → Personal Document Settings,
   add that complete Gmail address to the Approved Personal Document Email List.
5. Inspect `preview.html`, then set `delivery_enabled = true` and run:

```sh
python3 -m kindle_digest run
python3 -m kindle_digest status
```

`preview` never sends mail, even when delivery is enabled. Fixture mode never
sends mail either. The Gmail default is `smtp.gmail.com:587` with verified TLS.
iCloud is an equivalent alternative: use `smtp.mail.me.com:587`, your full iCloud
address and an Apple app-specific password. Port 465 uses implicit TLS when required.

If Google says “The setting you are looking for is not available for your
account,” first check whether 2-Step Verification is enabled at
<https://myaccount.google.com/security>. That message alone does not identify the
cause. Google also lists security-key-only verification, managed accounts and
Advanced Protection as reasons app passwords may be unavailable. Do not disable
Advanced Protection to make this job work; use another supported sender instead.

For iCloud, sign in at <https://account.apple.com>, open Sign-In and Security →
App-Specific Passwords, and generate one named “TLDR Kindle”. Apple requires
two-factor authentication for app-specific passwords. Store the password in the
same private password file, then change these local configuration values:

```toml
smtp_host = "smtp.mail.me.com"
smtp_port = 587
smtp_username = "YOUR_FULL_ICLOUD_ADDRESS"
sender_address = "YOUR_FULL_ICLOUD_ADDRESS"
```

Approve that exact iCloud sender in Amazon's Personal Document Settings before
enabling delivery. The Kindle destination and digest selection do not change.

An Apple app-specific password belongs to the Apple Account that generated it.
The Gmail address used to sign in to that Apple Account is separate from the
iCloud Mail SMTP username. For SMTP authentication, use the account's full
primary iCloud Mail address (normally `name@icloud.com`). If the custom domain
is hosted in iCloud Mail, `sender_address` can instead be an address configured
for that account at the custom domain. Keep `smtp_username` as the primary
iCloud Mail address and approve the actual `sender_address` in Amazon.

Treat the app-specific password as a sensitive mailbox credential. It is not
scoped to sending this digest, a specific recipient, or the label entered when
generating it. Apple's documented third-party access includes Mail, Contacts,
and Calendars; the same mail credential can authenticate incoming IMAP as well
as outgoing SMTP. This digest uses only SMTP and does not read the mailbox,
contacts, or calendars. Revoke this password individually under Apple Account →
Sign-In and Security → App-Specific Passwords when retiring the service.

Amazon may request email verification; check the sender's inbox on the first
test. Successful SMTP submission does not prove that Amazon converted the EPUB
or that the Kindle downloaded it. Verify the first issue on the actual Paperwhite.

## Weekday schedule

```sh
python3 -m kindle_digest schedule
```

The process must stay running. It checks every 30 seconds, runs weekdays at 08:30
America/Los_Angeles by default, follows daylight saving changes and catches up
if started later that weekday. It claims one attempt per local date persistently;
failures are logged and can be retried with `run` rather than repeatedly consuming
subscription usage. A separate lock prevents overlapping builds/sends. The server
or Mac running the process must be awake, connected and have a valid Codex login.

Submitted editions are skipped across restarts. Sent source URLs are excluded
from later editions. If SMTP disconnects during submission, the issue is marked
`uncertain` to prevent automatic duplicates. Check the sender's inbox and Kindle
before explicitly retrying with `python3 -m kindle_digest run --retry-uncertain`.
This provides conservative duplicate handling, not an exactly-once guarantee.

## Unraid image and template

The dedicated image is `ghcr.io/adaviscourt/tldr-kindle-digest:latest`. The new
`Build & Publish Kindle Digest` workflow builds AMD64 and ARM64 variants on a
published release or manual dispatch, after the tests pass. This image/workflow
is separate from the existing Slack image. Until that workflow is published and
run, the image is only available from a local build. If anonymous pulling is
desired, make the resulting GHCR package public before using it in Unraid.

Use `unraid/tldr-kindle-digest.xml` as the Unraid template. It exposes the API URL,
mail login, sender, Kindle address, delivery toggle, and weekday schedule directly
in Unraid. These environment values override the bundled container defaults, so
this installation does not need a hand-written TOML file. Other installations can
still use the existing local TOML or Compose setup below.

The template maps three private locations:

| Server path under `/mnt/user/appdata/tldr-kindle-digest` | Container path | Purpose |
| --- | --- | --- |
| `data/` | `/data` | EPUBs, previews, and delivery history |
| `codex/` | `/codex` | Writable persistent Codex authentication |
| `smtp-password` | `/run/secrets/smtp-password` (read-only) | App-specific mail password |

Create the password as a file before starting the container and restrict it to
mode 600. Keep Delivery Enabled false during setup. Copy the existing Mac's
`digest-output/` contents to `data/` to preserve its already-submitted history;
otherwise a fresh server installation can send the current edition again.

After adding the container, open its Console in Unraid and run:

```sh
codex login --device-auth
```

It displays a link and a short-lived code. Open that link in the browser on your
Mac or phone, sign in with the ChatGPT account that has your Codex subscription,
and approve the code. Device-code login may need enabling in ChatGPT security
settings first. A browser, GUI, or inbound login port inside the container is not
needed. Codex stores the login under `/codex`, which lives in the persistent
appdata folder. The CLI normally refreshes it automatically on later runs.
Container updates retain that folder; revoked sessions or refresh failures can
require signing in again. Do not bake these credentials into the image/template.

Verify the login and generate a preview from the same Console:

```sh
codex login status
python3 -m kindle_digest --config /app/kindle_digest/container.toml preview
```

After preview and Amazon sender approval, enable Delivery Enabled and container
Autostart in Unraid. No cron job, SSH service, or additional scheduler is required.
The process handles weekday scheduling itself. If setup already consumed today's
scheduled attempt, use `run` in place of `preview` for the first delivery, or wait
for the next weekday. Submitted edition history prevents repeats when preserved.

## Private Docker Compose deployment on the server

The existing Slack container does not change. This is a separate Compose project.
Use a private deployment directory on the server. Copy this repository's new
digest code/configuration there, with the local configuration kept out of Git.

Before starting, create `digest-output/`, `kindle-codex-home/`, and the password
file described above. In `kindle-digest.local.toml`, use:

```toml
output_dir = "/data"
smtp_password_file = "/run/secrets/smtp-password"
# Prefer the server LAN IP if mDNS is unavailable inside Docker.
base_url = "http://SERVER_LAN_IP:5000"
```

Build and sign in on that machine; this maintains an independent login and does
not copy the Mac's OAuth tokens. The Codex home volume is writable so the CLI
can refresh authentication between runs. No credential values belong in the image.

```sh
docker compose -p tldr-kindle -f docker-compose.kindle.yml build
docker compose -p tldr-kindle -f docker-compose.kindle.yml run --rm kindle-digest codex login --device-auth
docker compose -p tldr-kindle -f docker-compose.kindle.yml run --rm kindle-digest python3 -m kindle_digest --config /config/digest.toml preview
docker compose -p tldr-kindle -f docker-compose.kindle.yml up -d
docker compose -p tldr-kindle -f docker-compose.kindle.yml logs --tail 50
```

Device-code login may need to be enabled in ChatGPT security settings. Keep
`delivery_enabled = false` until the preview and approved sender are ready.
After configuration changes, restart the digest container to reload the file.

## Verification

```sh
python3 -m unittest discover -s kindle_digest/tests -v
```

Official references: [Codex authentication](https://learn.chatgpt.com/docs/auth),
[non-interactive mode and saved account auth](https://learn.chatgpt.com/docs/non-interactive-mode),
[Google app passwords](https://support.google.com/accounts/answer/185833),
[iCloud SMTP settings](https://support.apple.com/en-us/102525),
[Send to Kindle email](https://digprjsurvey.amazon.com/csad/help/node/G7NECT4B4ZWHQ8WV).
