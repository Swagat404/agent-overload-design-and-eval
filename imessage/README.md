# OpenPoke on iMessage

Text OpenPoke from your phone. A small bridge built on [Photon Spectrum](https://photon.codes/docs/spectrum-ts)
passes your iMessages to the OpenPoke server, and sends everything OpenPoke says back to you as iMessages:
replies, finished background jobs, email alerts and reminders.

```
your iPhone ⇄ Photon (iMessage line) ⇄ bridge (src/index.ts) ⇄ OpenPoke server (localhost:8001)
```

## Run

```sh
npm install
OPENROUTER_API_KEY=... ./start.sh     # or put OPENROUTER_API_KEY in ../.env
```

`start.sh` starts the server and the bridge, restarts either if it exits, and stops both on Ctrl-C. The server
listens on localhost only, because its API has no login and it can act on your email.

## Configure

| file (gitignored) | what | how |
|---|---|---|
| `.env` | `PROJECT_ID`, `PROJECT_SECRET` of your Photon project | `npm create spectrum-project` writes it; or `photon projects secret <id>` |
| `bridge.env` | `OPENPOKE_OWNER` (your phone, E.164), `OPENPOKE_URL` | copy `bridge.env.example` |
| `../.env` | `OPENROUTER_API_KEY`; for email, `COMPOSIO_API_KEY` and `COMPOSIO_GMAIL_AUTH_CONFIG_ID` | see `../.env.example` |

On Photon's Free and Pro plans you text the number Photon assigned to your user
(`photon spectrum users list --json`, field `assignedPhoneNumber`), from the phone registered on the project.
Only that phone is served; texts from anyone else are ignored.

## Email

OpenPoke reads and writes Gmail through [Composio](https://composio.dev). With `COMPOSIO_API_KEY` and
`COMPOSIO_GMAIL_AUTH_CONFIG_ID` in `../.env`, connect your inbox once (it opens Google's consent page):

```sh
curl -s -X POST localhost:8001/api/v1/gmail/connect -H 'Content-Type: application/json' -d '{"user_id": "owner"}'   # open redirect_url
```

## What the bridge does

- Turns markdown into plain text (iMessage shows it literally) and splits long replies at paragraph or sentence
  boundaries (`src/format.ts`, tested by `npm test`).
- Shows "typing…" while OpenPoke works on your message, and marks your texts read.
- Starts after whatever is already in the chat, so nothing old is re-sent after a restart.
- Logs lengths, never message text or credentials.

`npm run typecheck` and `npm test` check it.
