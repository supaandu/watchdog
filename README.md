# Watchdog

An AI interruption filter for your iPhone messages, on your Windows PC.

**Put the phone away and let Watchdog look over it for you**. This app reads the iPhone's notifications and texts
over Bluetooth, holds everything that can wait, and lets through only what matters: calls, people you
choose, urgent words, and messages Claude judges important. After the session you review what was
held, and your answers teach it what matters to you.

It also works as a phone connector on the PC: a History of conversations, replying to texts, new
messages, group replies and your contacts. This reduces the friction between checking messages and getting back to your work, 
cutting out the temptation of using other apps. 

**You'll be able to keep your connection without compromising your concentration.**

No app is installed on the iPhone. Watchdog connects as a Bluetooth accessory, the same way a car
kit or smartwatch does. Your data stays on your PC.

## What you need

- A **Windows 11** PC with Bluetooth (Bluetooth LE)
- An **iPhone** with the language set to **English (US)** (made and tested on iOS 26)
- **Python 3.12**: from [python.org](https://www.python.org/downloads/); tick "Add python.exe to PATH"
- Optional, for the AI: a Claude API account (see step 5). Without it, the rules still work.

## Setup

### 1. Download

Download this repository (green **Code** button → **Download ZIP**, then unzip) or clone it:

```powershell
git clone https://github.com/supaandu/watchdog.git
```

### 2. Install

In PowerShell:

```powershell
cd watchdog\app
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### 3. Pair the iPhone

1. Quit **Phone Link** if you use it (it competes for the same connection).
2. Windows: **Settings → Bluetooth & devices → Add device → Bluetooth**, pick your iPhone and confirm
   the code on both.
3. iPhone: **Settings → Notifications → Messages → Show Previews → Always**, so message text is
   shared.

### 4. Start Watchdog

```powershell
.venv\Scripts\python service.py     # the listener: leave this window open
```

In a second PowerShell window, in the same folder:

```powershell
.venv\Scripts\python focus_app.py   # the tray icon and windows
```

Then on the iPhone, open **Settings → Bluetooth → (i) next to your PC** and turn on
**Share System Notifications**, **Show Message Notifications** and **Sync Contacts**. The last two
appear once the listener is running.

The tray icon shows the link: **green** = notifications flowing, **red** = link down, **grey** =
listener not running. Right-click it for everything else.

### 5. Turn on the AI (optional)

Watchdog asks Claude (model `claude-haiku-5-5`) about messages that no rule decides. Sign in once:

```powershell
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Or copy `.env.example` to `.env` (same folder) and put your API key after `ANTHROPIC_API_KEY=`.
API use is billed to your Claude Console account. In the tray menu you can set the AI to
**live** (it can interrupt you), **shadow** (it only notes what it would have done) or **off**.

### 6. Start with Windows (optional)

```powershell
powershell -ExecutionPolicy Bypass -File install_startup.ps1     # undo: uninstall_startup.ps1
```

This starts the listener (hidden) and the tray window whenever you sign in.

## Using it

- **Start focus session…**: optionally until a time ("3pm") and with a note about what you're doing.
  During the session:
  - calls, your **Always interrupt me for…** people and urgent words ("urgent", "call me", "911"…)
    always get through;
  - other messages from people go to the AI;
  - everything else waits in **Show held messages**.
- **After the session**, the summary asks for each held message whether it should have
  interrupted you. Your answers become examples for the AI next time.
- **History**: the last 30 days of conversations. Reply from the bar at the bottom.
  **Orange lines** mark times the PC wasn't receiving, when texts may be missing.
- **New message…**: search your contacts, or type a number or email.
- **Privacy views**: during a session, Held and History can show names only or counts only.
  Revealing more asks first.

### Group replies

Bluetooth can only send to one person, so group replies go through an iPhone Shortcut. Watchdog
texts your own number a coded message, and your Shortcut automation sends it to the group. Set it up
once from the tray: **Group replies…** shows the exact steps and your secret code. The first time
you reply to a group, you confirm who is in it.

## Privacy

- Everything stays on your PC except what Claude needs to judge a message during a focus session:
  your session note, the app, sender, group name and text, recent messages in that thread, and past
  decisions you corrected. Messages that a rule already decides (calls, your "always" list) are never
  sent.
- Data is stored in `%LOCALAPPDATA%\Watchdog` and deleted after 30 days.
- Contacts are kept in memory only, never written to disk.
- Logs never contain names, numbers or message text.

## Troubleshooting

- **Tray icon red / "no paired iPhone"**: check that Bluetooth is on and the iPhone is unlocked
  nearby, and that **Share System Notifications** is on for the PC.
- **"The iPhone does not offer messages/contacts right now"**: quit Phone Link, then turn Bluetooth
  off and on **on the iPhone**, then tray → **Reload contacts**.
- **"Not sure the text went out"**: the link dropped while sending. Check Messages on the iPhone
  before sending again.
- **Logs**: `%LOCALAPPDATA%\Watchdog\listener.log` and `window.log`.

## Limits

- iOS shares notifications and the 10 newest received texts. It does not share texts you type on the
  phone, older chat history, or who is in a named group.
- Texts that arrive while the PC is off, in muted chats, or in a chat open on the phone make no
  notification. They show in History as "no notification", in the sender's own thread.
- Number matching assumes US numbers (last 10 digits); other formats fail to match rather than going
  to the wrong person.
- Message wording rules expect an English (US) iPhone.

## For developers

```powershell
cd app
.venv\Scripts\python -m pytest -q     # quick test run (~25 s)
sh check.sh                           # lint + every property test at full count (~30 s to 2 min)
.venv\Scripts\python eval_judge.py    # AI accuracy check on invented messages (uses the API)
```

`check.sh` runs before each commit once you enable the hook with
`git config core.hooksPath .githooks`, and on every push through GitHub Actions, which also
installs from `requirements.txt` alone to catch a missing package.

## License

MIT. See `LICENSE`.
