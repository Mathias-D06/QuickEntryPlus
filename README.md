# Quick Entry Plus

**Version 1.7.0** · Windows 11 · `QuickEntryPlus-1.7.0-win64.zip` (exe + this README)

A small Windows 11 companion for Claude Desktop's quick entry pop-up (Ctrl+Alt+Space). It docks a
slim toolbar beside the pop-up with three Mac-style extras:

| Button | Hotkey | What it does |
|---|---|---|
| 📷 Screenshot | Alt+S | Drag-select part of the screen and send it to Claude with your draft |
| 🪟 Attach window | Alt+W | Capture the window you were in before opening the pop-up and send it |
| 🎤 Dictate | Alt+M | Transcribed on this PC with Whisper, or Windows voice typing (see [Voice](#voice)) |

It never modifies Claude Desktop. It's a separate app that watches for the pop-up and sits next
to it. The toolbar never takes focus, so the pop-up stays open while you use it.

## Install

1. Unzip `QuickEntryPlus-1.7.0-win64.zip` and put `QuickEntryPlus.exe` somewhere permanent,
   for example `%LOCALAPPDATA%\Programs\QuickEntryPlus\`. The start-with-Windows shortcut
   points at wherever the exe is when you turn that option on. `SHA256SUMS.txt` beside the
   build lists the files' checksums (`Get-FileHash QuickEntryPlus.exe` in PowerShell).
   To upgrade, quit the old copy from the tray and replace the exe.
2. Run it. Windows SmartScreen may warn because the exe isn't signed: choose **More info →
   Run anyway**.
3. Find the clay **+** icon in the tray. Windows 11 puts new icons in the hidden overflow (the
   **^** arrow); drag it onto the taskbar to keep it visible.
4. Right-click the icon and tick **Start with Windows** if you want it running all the time.

Requirements: Windows 11 and Claude Desktop with quick entry enabled. Nothing else: the exe
includes Python and every library.

## Using it

Open the pop-up as usual (Ctrl+Alt+Space, or your remapped Copilot key). The toolbar appears to its
right, or below it if there's no room, and disappears when the pop-up closes. Hover a button to
see its hotkey. The window button's tooltip names the window it will capture.

**Where screenshots go.** Claude's quick entry pop-up on Windows ignores pasted images (tested
with every common clipboard format), so screenshots and window captures go to a **new chat in
the main Claude window**, along with whatever you'd typed in the pop-up. The app pastes only
after Windows UI Automation confirms that Claude Desktop's main window is in front and keyboard
focus is in the message box of a **new** chat (`claude.ai/new`), never an existing chat or a
browser tab. If it can't confirm that, nothing is typed or pasted: the image stays on your
clipboard and a message tells you so. If you copy something else while Claude is opening,
nothing is pasted either, so your copied text can't end up in the chat. The draft is cleared
from the pop-up the next time you open it.

Captures and transcripts the app puts on the clipboard are kept out of clipboard history (Win+V)
and Cloud Clipboard sync.

**Cancelling a screenshot:** Esc or right-click returns you to the pop-up.

**Hotkeys** exist only while the pop-up is open, so Alt+S, Alt+W and Alt+M keep working normally
in other apps.

### Voice

- **`whisper`** (default): click 🎤 to record (the button gets a pulsing clay ring), click again
  to stop (a spinner shows). Whisper transcribes it **on this PC**, free and offline, with
  punctuation and with filler sounds (um, uh, er) removed, and the text is typed into the pop-up.
  If it fails, the app falls back to Windows voice typing and tells you why. If you've moved on
  by the time it's done (the pop-up closed, or you paused the app), the transcript goes on your
  clipboard instead. The app never reopens the pop-up or switches the microphone on by itself.
- **`windows`**: opens Windows voice typing (Win+H) in the pop-up. Press the 🎤 button or Alt+M,
  then speak. It stops by itself after a pause, or press Esc.

Whisper uses the `base` model (about 1 s for a short question on a laptop CPU). It's downloaded
once from Hugging Face, in the background, the first time the app starts with Whisper as the voice
engine or push-to-talk on (about 140 MB, into
`%USERPROFILE%\.cache\huggingface`), then runs with no network at all. `"whisper_model": "small"`
is more accurate but about 4 times slower; the `.en` models (`base.en`, `small.en`) are
English-only. No recording ever leaves your PC, and there's no account or API key.

## Answer card (ask Claude without opening its window)

Press **Ctrl+Alt+Shift+Space** (or the Copilot key, once remapped: see below). Quick Entry Plus
opens its own input bar, styled like Claude's pop-up. Type a question and press Enter; the answer
streams into a card below the bar, as rendered Markdown with a **Copy** link on each code block.
Ask follow-ups in the same bar: they continue the same conversation.

- **📷 / 🪟 / 🎤** on the bar (or Alt+S / Alt+W / Alt+M while it's focused) attach a screenshot
  or the window you were in, or dictate into the bar. Attached images go with your next question.
- **Esc** closes the bar and card and stops Claude. The conversation continues next time you open
  the bar. **New** starts a fresh one.
- **Open in Claude** copies the conversation and opens a new chat in the Claude app, for when a
  quick question turns into real work.
- The card grows to at most about 60% of the screen, then scrolls. It stays on top, but it never
  takes focus by itself: a streaming answer won't pull you out of another window. If you click
  away before asking anything, the bar closes like Claude's pop-up.
- **Move it** by dragging the six-dot grip that appears at the bar's left edge on hover, or any
  gap around the buttons. The text field, the logo and the buttons keep their clicks. The bar and
  card move together, with Windows' own dragging. Where you drop it is remembered for that
  monitor (in `%APPDATA%\QuickEntryPlus\positions.json`), and it's kept inside the screen's
  work area, never off-screen or under the taskbar. Near the bottom of the screen the card opens
  above the bar. Double-click the grip, or Tray → **Reset position**, to put it back at the
  top centre.
- It opens and closes with a short fade and scale, the card grows smoothly as the answer
  streams, and three pulsing dots show while Claude thinks. All of it turns instant when Windows'
  **Animation effects** setting (Settings → Accessibility → Visual effects) is off, or with
  `"animations": false`.

**How it answers.** It runs **Claude Code in headless mode** on your own Claude Pro/Max sign-in.
There's no API key, and answers count towards your plan's usage like any Claude chat. Each
conversation runs:

- **in a scratch folder** (`%APPDATA%\QuickEntryPlus\workspace`), never in your projects;
- **with no tools at all**, so it can't read or change files or run commands (images are sent
  inside the message);
- **without your settings, hooks, plugins, MCP servers or `CLAUDE.md`**;
- **with a short system prompt**: *"You are a quick desktop assistant. Answer concisely; the user
  is in the middle of other work."*

A Claude process is started as soon as you open the bar, so answers begin about a second after
Enter. Windows kills it, along with anything it started, if Quick Entry Plus ever exits, so no
processes are left behind. Captures are deleted when you press New and when the app starts.

**One-time setup:**
1. Have `claude.exe`: the copy bundled with Claude Desktop is found automatically, or a
   standalone `claude.exe` on `PATH`. An npm install's `claude.cmd` shim is never used, because
   cmd.exe would re-parse the arguments.
2. Sign Claude Code in. The copy bundled with Claude Desktop isn't signed in on its own. If the
   card says so, it shows the exact command to run: `& "<path to claude.exe>" auth login`. Sign in
   with your Claude account in the browser. Tray → **Open log**, or `QuickEntryPlus.exe
   --selftest`, shows whether it's signed in.
3. Point the Copilot key at the bar: **PowerToys → Keyboard Manager → Remap a shortcut**. Edit
   your existing mapping **Win+Shift+F23 → Ctrl+Alt+Space** so it maps to **Ctrl+Alt+Shift+Space**
   instead. Claude's own pop-up still opens with Ctrl+Alt+Space from the keyboard, with the
   docked toolbar as before.

**Your Claude account only.** Quick Entry Plus never calls an API or uses an API key. It removes
`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `GEMINI_API_KEY` and `GOOGLE_API_KEY` from Claude
Code's environment, so a key set on your PC can't be used. At start-up and each time you open the
bar it runs `claude auth status`. If Claude Code isn't signed in with a claude.ai account (a
Console login, Bedrock or Vertex would be billed as API use), the tray shows a warning and the
card shows it instead of answering.

### Claude or Gemini 4 Hydrogen

**Click the logo** at the left of the bar (or press **Alt+G** while the bar has focus) to switch
the card between **Claude** and **Gemini 4 Hydrogen**; click again to switch back. The logo
flips to the other model's mark, and the accent colour (links, selection, the thinking dots and
the card's top border) follows, so you can always see which one is answering. Clicking the logo
never drags the bar. The last model you used is remembered (in `%APPDATA%\QuickEntryPlus\state.json`,
not your settings file).

Each model keeps its own conversation: Claude continues with `--resume`, Gemini with
`--conversation`, and **New** starts afresh for both. If you switch in the middle of a
conversation, your next question takes the conversation so far along as context, so the other
model doesn't start cold. Recent conversations reopen with the model that had them. You can't
switch while an answer is still coming in.

Gemini runs through the **Antigravity CLI** (`agy`) on your Google sign-in, with no API key
(the same four key variables are removed from its environment). Install Antigravity and sign in
once. The model is `gemini-4-hydrogen-medium`; `"hydrogen_level"` picks `low`, `medium`, `high`
or `xhigh` (faster to more thorough).

What's different about Gemini here:
- **It can read files on your PC.** agy is an agent with tools, and the only way it sees a
  screenshot is by opening the image file. Quick Entry Plus starts it with `--sandbox` and
  one-run permission rules (never saved to Antigravity's settings) that deny running commands,
  writing or editing files, the web, MCP servers, the browser and sub-agents. Those rules don't
  reach all of agy's tools (messages to other sessions, schedules, workflows and background
  tasks get through them), so every tool call also passes a hook in the app's own workspace
  folder (`%APPDATA%\QuickEntryPlus\workspace\.agents\hooks.json`) that refuses anything but
  reading files and its own checklist, including tools a later agy adds. It can read what you
  can and show it in the card, but it can't change anything or send it anywhere. Claude, by
  contrast, runs with no tools at all.
- **Your own agy hooks still run.** agy adds hooks from your own agy settings to the app's.
  Which answer wins when one of yours allows a tool the app's hook refuses isn't documented, so
  keep your own hooks to refusing or asking.
- Screenshots take a few seconds longer (it opens the image with a tool), and its first answer
  in a conversation carries the "answer concisely" brief, as agy has no system-prompt option.
- There's no sign-in status command for agy: a sign-in problem shows as an error in the card.

(Gemini CLI itself can't be used: it no longer accepts a Google sign-in for personal accounts,
"This client is no longer supported…".)

### On a PC where nothing is signed in yet

The card works out which engines it can use, in the background: at start-up, and again when
you open the bar if something was missing. It checks Claude Code (`claude auth status`, a
claude.ai sign-in only), Gemini (`agy models`), Local (Ollama, if you turned it on) and Claude
Desktop. No API keys are involved anywhere.

If the model you chose can't answer here, the next one that can does: your choice first, then
**Claude → Gemini → Duck.ai (Guest mode) → Local → Claude Desktop → your browser**. A small
badge on the bar says so
("Using Local"); hover it for the reason, click it for **Engine setup**. Your choice (the logo)
stays as it is, and is used again as soon as it works. If an engine turns out not to be signed in
while you ask, that question goes once more to the next engine, with the conversation so far
and its screenshots.

**Hand-offs**, when nothing answers in the card, take the question out of it, after one click
(tick "Don't ask again" to skip that next time; Engine setup turns it back on). Mid-conversation,
the conversation so far goes along (its last 4,000 characters). Esc, Pause or New stops a
hand-off that hasn't been sent yet.
- **Claude Desktop**: starts Claude if needed (the browser instead if it can't be started, or
  its window doesn't show within about 10 s), then types the question into its pop-up (your
  `popup_shortcut`) and sends it. If the pop-up already holds a draft of yours, or with a
  screenshot, it opens a new chat in Claude's window instead (the pop-up ignores pasted images),
  pastes, and sends, but only after checking it really is a new chat's message box. Once it's
  sent, the card says the answer appears in the Claude window; any other screenshots are saved
  to `Pictures\Quick Entry Plus`.
- **Your browser**: copies the question (and the first screenshot; any others are saved to
  `Pictures\Quick Entry Plus`) and opens claude.ai, or Gemini if that's your choice (even when
  agy isn't installed). Paste with Ctrl+V. With a screenshot the card stays open: if only the
  screenshot pastes, copy the question from there.

**Engine setup** (shown once when no CLI is signed in; later from the tray or the badge) lists
what works here, with buttons that open a terminal window to sign in: Claude (`claude auth
login`, the copy that comes with Claude Desktop) or Gemini (`agy acp --login`; if that doesn't
sign you in, run `agy` on its own). If the command fails, the window stays open until you press
a key, so you can read why. The engine is checked again when the window closes.

**Local** (off by default): a model on this PC through [Ollama](https://ollama.com), free and
offline. Install Ollama, set `"local_engine": true`, and click **Download gemma3:4b** in Engine
setup (about 3 GB; it runs on a laptop CPU or GPU and can read screenshots). It then joins the
logo's switch (Claude → Gemini → Local). It has no tools and no memory of its own: each question
carries the conversation so far. It always runs on this PC: an `OLLAMA_HOST` pointing elsewhere
is ignored, and Ollama's hosted (`-cloud`) models aren't accepted as `ollama_model`. If Ollama is
installed but not running, Engine setup says so (start the Ollama app).

**Guest mode (Duck.ai)**: when Claude and Gemini can't answer, the card shows
[Duck.ai](https://duck.ai), DuckDuckGo's free, private AI chat, right inside it. The bar's
badge and the logo say "Guest · Duck.ai". It works by paste: when you ask in the bar, your
question (with any selected or clipboard text, and the first screenshot; others are saved to
`Pictures\Quick Entry Plus`) goes on the clipboard, Duck.ai's panel opens with the keyboard in
it, and a hint says **Ctrl+V, Enter**. This app never types, clicks, sends or reads anything on
the page: you paste and send it yourself, and the answer stays in Duck.ai. Mid-conversation,
the conversation so far goes along on the first paste.
- Duck.ai's own model picker, image upload and voice chat work in the panel. Voice chat asks
  once for the microphone (in the card; your answer is remembered, and if you don't answer it
  asks again next time). Only Duck.ai's own pages can ask; any other site, and any other
  permission, is refused. Windows must also let desktop apps use the microphone.
- Its data (your Duck.ai settings and recent chats) lives in its own profile,
  `%APPDATA%\QuickEntryPlus\webprofile`, never shared with your browser. **Clear Guest data…**
  in the tray deletes it.
- Links and pop-ups open in the panel (Back returns), or in your browser with
  `"guest_links": "browser"`. Duck.ai's own downloads (images it makes) go to your Downloads
  folder; other sites' downloads aren't saved from the panel.
- Clicking away doesn't close it (you'll be copying things from other windows): Esc in the bar
  or its ✕ does. Esc inside the page is Duck.ai's. It stays loaded for 10 minutes after you
  close it, then frees its memory. **New** opens a new Duck.ai chat.
- If duck.ai doesn't load (offline or blocked), the panel says so with **Retry**, and a question
  waiting for it goes on to Claude Desktop or your browser in the card. Esc, New or Pause drop a
  question still waiting for it. When Claude or Gemini works again, the panel makes way. Local
  comes after Duck.ai: to use Local instead, pick it with the logo, or turn Guest mode off.
- `"guest_mode": false` turns it off (and its browser engine never starts).

Screenshots, window captures and dictation work whatever engine is (or isn't) available.

### Background jobs

Press **Ctrl+Enter** instead of Enter: the question runs in the background and the card
closes, so you can carry on working. Plain Enter is unchanged. Screenshots, window captures and
selected text go with it, and so does the conversation so far (its last 4,000 characters). It
runs on Claude or Gemini 4 Hydrogen, whichever the card is using (with Local picked, whichever
of the two works here).

- **While it runs:** a **1 running** chip on the bar and a number on the tray icon. Click the chip
  (or Tray → **Background jobs…**) for the list: each job's question, status and time, what it's
  doing (searching the web, writing) or how it ended, and **Cancel**, **Retry** and **Open**.
- **When it finishes:** a Windows notification, "Claude finished: …". Click it (or **Open**) for
  the answer in the card; follow-ups continue the same session. Finished jobs are in **Recent**
  too.
- **What a job can do:** search and read the web (`job_web`), nothing else: no commands, no
  files written, no MCP servers, no settings files, no API key (they're stripped, as for the
  card). Gemini reads files only to see a job's screenshots (a job without any can't read files
  at all), so a Gemini job with screenshots has no web: agy can't limit reading to one folder,
  and file reading plus the web could send your files somewhere. Its other tools are refused by
  the same hook as in the card. Claude stops after `job_max_turns` turns, and both stop after
  `job_timeout_minutes`; what they wrote by then is kept. At most `max_jobs` run at once; the
  rest wait.
- **The web works both ways:** a page a job reads could try to steer it, and what you sent with
  the question (selected text, the conversation so far) could end up in a search or a link it
  opens. For anything private, turn `job_web` off or ask in the card instead. agy may also load
  your own agy settings; the job's deny rules apply on top of them.
- **Output** goes straight from the CLI to `%APPDATA%\QuickEntryPlus\jobs\<id>.jsonl`, so closing
  the card loses nothing. The last 30 jobs are kept. Each job runs in its own Windows job
  object: Cancel, Quit, signing out or a crash ends it and anything it started.
- **Quitting** with jobs running asks first, then stops them. They show as **Interrupted** next
  time, with Retry (and Open, for what they wrote and their session). Jobs stopped by a crash or a
  restart show the same way, with a notification.
- **Guest mode** can't run them: Ctrl+Enter says so, and your question stays in the bar.
- They use your plan's limits like any other Claude or Gemini use (several at once use them up
  faster). A laptop that sleeps pauses them; the time limit still counts, so a long sleep can
  end one.

### More ways to ask

Each of these can be switched on or off in the settings file. Push-to-talk is **off** by
default (it changes what Caps Lock does): turn it on with
`"push_to_talk": true`.

| Feature | How | Notes |
|---|---|---|
| **Push-to-talk** (off by default) | Hold **Caps Lock**, speak, release | A small "Listening…" pill shows while you hold the key. Your words are transcribed on this PC with Whisper and sent straight to the answer card, unless the bar already has your typing, an attachment or a chip: then they're added and you press Enter. **Esc** while holding discards the recording. While this is on, Caps Lock doesn't toggle capitals; **Shift+Caps Lock** still does. A quick tap does nothing. Locking Windows, sleep, a UAC prompt, an admin window coming to the front, Pause, or 5 minutes of holding all discard the recording |
| **Double-tap** | Tap **Ctrl** twice quickly (within ~300 ms) | Opens the bar. Shortcuts like Ctrl+C, holding Ctrl, or typing between the taps don't count. Can be Alt instead |
| **Recent** | The 🕘 button on the bar | Your last 10 conversations, titled by their first question. Choosing one shows its history and continues it with `--resume`; if Claude Code no longer has that session, the conversation continues in a new one with the old text sent as context. Stored in plain text in `%APPDATA%\QuickEntryPlus\sessions.json` (saved after each answer, never after an error) |
| **Open full Claude** | **Ctrl+Alt+Shift+C** | Brings Claude Desktop's main window to the front (restoring it if minimised; never one of its dialogs), or starts Claude |
| **Ask about selection** | Select text anywhere, press **Ctrl+Alt+Shift+Q** | Opens the bar with a removable **Selected text** chip that's sent with your question. Where the app exposes its selection through UI Automation it's read directly, with no keystrokes and no clipboard use. Otherwise it copies the selection and puts your whole clipboard back (every format: text, HTML, images, files), unless something else was copied meanwhile. Windows Terminal, the console and Git Bash get Ctrl+Insert, so a running program is never interrupted; in other terminals (PuTTY, Alacritty, WezTerm, ConEmu, terminals inside VS Code or JetBrains…) it sends nothing and asks you to copy yourself. Password fields and admin windows are refused |
| **Clipboard chip** | Open the bar within 30 s of copying something | An **Attach clipboard** chip (or **Attach copied image**). Click to attach, ✕ to dismiss. Only copies made in other apps count, never ones marked private (password managers) and never this app's own; if the clipboard changes after the chip appears, nothing is attached |

**How push-to-talk and double-tap work.** They need a low-level keyboard hook, which sees every
keystroke on the system. It's kept minimal:
- it runs on its own thread and is installed only while one of them is on (and not while paused);
- it swallows nothing but the push-to-talk key (and Esc while that key is held), and passes
  every other key straight through (220 typed keystrokes arrived intact in testing);
- it does no logging or other slow work per key, because Windows silently removes a hook that
  takes too long;
- it ignores synthetic keystrokes, so PowerToys remaps and the app's own keystrokes (which carry
  their own tag) can't trigger it.

**PowerToys and other keyboard tools.** Low-level hooks run newest first. PowerToys Keyboard
Manager sees a key before this app only if it hooked in later, so whichever started last wins.
A key that PowerToys remaps reaches this app as a synthetic keystroke and is ignored, so you
can't remap another key *to* the push-to-talk key; remap Caps Lock itself (or pick another
`push_to_talk_key`) instead. If push-to-talk stops reacting after you restart PowerToys, toggle
`push_to_talk` off and on (or restart the app) so its hook is installed again.

All hotkeys are registered globally. If another program already owns one, the log says
`couldn't register …` and a message appears once.

## Shortcut map

There are two quick entries: **Claude's own pop-up** (Claude Desktop owns its shortcut) and the
**Quick Entry Plus bar** (this app registers its shortcut). They must be on different combos.

| Shortcut (default) | Opens / does | Works | Setting |
|---|---|---|---|
| **Ctrl+Alt+Space** | **Claude's own pop-up**, with the docked toolbar beside it | Everywhere (Claude Desktop's shortcut) | Set in Claude Desktop; tell this app with `popup_shortcut` |
| **Ctrl+Alt+Shift+Space** | **The Quick Entry Plus bar** and answer card (again: close it) | Everywhere | `ask_hotkey` |
| **Copilot key** | Whatever PowerToys sends: point it at **the Plus bar** (`ask_hotkey`) | Everywhere | PowerToys → Keyboard Manager → Remap a shortcut |
| Double-tap **Ctrl** | The Plus bar | Everywhere, unless Alt, Shift or Win is held | `double_tap`, `double_tap_key` (`Ctrl` or `Alt`) |
| **Ctrl+Alt+Shift+C** | Claude Desktop's main window | Everywhere | `open_claude_hotkey` |
| **Ctrl+Alt+Shift+Q** | The Plus bar, with your selection attached | Everywhere | `ask_selection_hotkey` |
| Hold **Caps Lock** (off by default) | Dictate a question to the Plus bar | Everywhere | `push_to_talk`, `push_to_talk_key` |
| **Alt+S / Alt+W / Alt+M** | Screenshot, attach window, dictate: into Claude's pop-up (sent to a new chat) | While Claude's pop-up is open | `hotkeys` |
| **Alt+S / Alt+W / Alt+M** | The same, attached to the Plus bar's question | While the Plus bar has focus | `hotkeys` |
| **Alt+G** (or click the logo) | Switches the card between Claude and Gemini 4 Hydrogen | While the Plus bar has focus | `model_toggle_key` |
| **Ctrl+Enter** | Runs the question as a background job and closes the bar | In the Plus bar | — |
| **Esc** | Closes the Plus bar (Claude's pop-up has its own Esc) | In the Plus bar | — |

**Copilot key:** map it to the same combo as `ask_hotkey`. With the defaults that's
**Win+Shift+F23 → Ctrl+Alt+Shift+Space**. If you swap the two (Claude's pop-up on
Ctrl+Alt+Shift+Space, `"ask_hotkey": "Ctrl+Alt+Space"`, `"popup_shortcut": "Ctrl+Alt+Shift+Space"`),
map it to **Ctrl+Alt+Space**, then press it once: if Claude's pop-up opens instead of the bar,
PowerToys let the Copilot key's own Shift through, and the default layout is the one that works.

Rules the app enforces: it registers its hotkeys only after reading your settings; two settings
on one combo get a warning; it never sends `popup_shortcut` if that's one of its own hotkeys;
keys it sends (Win+H, Ctrl+A) wait until your shortcut's modifiers are released. PowerToys
**Find My Mouse** set to "press Left Ctrl twice" also reacts to double-tap Ctrl: the app warns
you; use `"double_tap_key": "Alt"` or change Find My Mouse's activation.

## Settings

Tray → **Open settings file** opens `%APPDATA%\QuickEntryPlus\settings.json`. Changes apply as
soon as you save.

```json
{
  "toolbar_position": "auto",
  "popup_shortcut": "Ctrl+Alt+Space",
  "hotkeys": { "screenshot": "Alt+S", "window": "Alt+W", "voice": "Alt+M" },
  "voice_engine": "whisper",
  "whisper_model": "base",
  "transcript_cleanup": true,
  "push_to_talk": false,
  "ask_selection_hotkey": "Ctrl+Alt+Shift+Q"
}
```

| Setting | Values |
|---|---|
| `toolbar_position` | `auto` (right of the pop-up, below if no room), `right`, `below` |
| `ask_hotkey` | Opens the answer card's input bar (default `Ctrl+Alt+Shift+Space`). Always registered while the app runs (not while paused) |
| `voice_autosend` | `true`: a question dictated into the bar is sent as soon as it's transcribed (Whisper voice engine only) |
| `push_to_talk`, `push_to_talk_key` | `true`/`false` (default `false`); `CapsLock`, `ScrollLock`, `Pause`, `RightCtrl`, `RightAlt`, `Insert` or `F1`–`F24` |
| `double_tap`, `double_tap_key` | `true`/`false`; `Ctrl` or `Alt` |
| `recent_sessions` | `true`/`false`: keep the last 10 conversations and show 🕘 |
| `open_claude_hotkey`, `ask_selection_hotkey` | A hotkey, or `""` to turn it off (defaults `Ctrl+Alt+Shift+C`, `Ctrl+Alt+Shift+Q`). Ctrl+Alt+letter or digit without Shift is AltGr on many non-English layouts (Ctrl+Alt+Q types @ on German keyboards), so it's accepted but you get a warning |
| `clipboard_chip` | `true`/`false`: offer to attach something copied in the last 30 s |
| `animations` | `true`/`false` (default `true`): open/close, card, chip and button animations. Also off whenever Windows' Animation effects setting is off |
| `hydrogen_level` | `low`, `medium` (default), `high` or `xhigh`: Gemini 4 Hydrogen's reasoning level in the card |
| `model_toggle_key` | The bar's Claude/Gemini switch (default `Alt+G`, only while the bar has focus), or `""` to turn it off |
| `local_engine` | `true`/`false` (default `false`): answer with a model on this PC through Ollama |
| `ollama_model` | The Ollama model for Local (default `gemma3:4b`) |
| `guest_mode` | Duck.ai in the card when nothing else can answer (default `true`) |
| `guest_links` | Where Duck.ai's links open: `panel` (default) or `browser` |
| `max_jobs` | Background jobs running at once, `1`–`5` (default `3`); the rest wait |
| `job_timeout_minutes` | A background job is stopped after this long, `1`–`120` (default `15`) |
| `job_max_turns` | Claude's background jobs stop after this many turns, `1`–`50` (default `10`) |
| `job_web` | `true`/`false` (default `true`): background jobs may search and read the web, their only tools |
| `popup_shortcut` | Claude's quick entry shortcut, used to reopen the pop-up (after a cancelled screenshot, for example). Change it if you changed Claude's |
| `hotkeys` | Modifiers `Alt` `Ctrl` `Shift` `Win`, plus `A`–`Z`, `0`–`9`, `Space`, `Tab` or `Enter` (these need at least one modifier), or `F1`–`F24`. `""` turns a hotkey off |
| `voice_engine` | `whisper` (on this PC) or `windows` (Win+H). An old `gemini` value means `whisper` |
| `whisper_model` | `tiny`, `base`, `small`, or `tiny.en`, `base.en`, `small.en` (English only) |
| `transcript_cleanup` | `true`: drop filler sounds (um, uh, er). `false`: exactly what Whisper heard |

If the file isn't valid JSON, the app uses the defaults and tells you, but never overwrites your
file. A single bad value falls back to its default, with a message naming it.

## Tray menu

**Pause** (or left-click the icon) hides the toolbar and frees the hotkeys and keyboard hook
until you resume. It also discards any recording, cancels a screenshot or paste in progress, and
drops a transcription or selection copy that finishes while paused.
**Start with Windows**, **Open settings file**, **Open log**, **Reset position** (the answer
bar back to the top centre, forgetting where you dragged it), **Engine setup…** (which engines
work here, and buttons to sign in), **Clear Guest data…** (deletes Duck.ai's profile, after
asking), **Background jobs…** (the Jobs list), **Quit** (asks first while jobs are running).

Log: `%APPDATA%\QuickEntryPlus\qeplus.log` (1 MB, 3 old copies kept). Unexpected errors are
logged and shown as a small message; they never crash the app.

## Troubleshooting

| Problem | Try |
|---|---|
| No toolbar | Is it paused (grey icon)? Open the log: a "pop-up shown" line should appear each time you open the pop-up. If not, a Claude update may have changed the pop-up window; see [How it works](#how-it-works) |
| "Alt+S is taken by another app" | Pick another combo in `hotkeys` |
| Whisper always falls back to Windows voice typing | The log has the error. The first use needs a network connection once, to download the model |
| "Claude Code is signed in with …, not your Claude account" | Run `& "<path to claude.exe>" auth login` (the warning shows the path) and choose your Claude account |
| "Couldn't find Claude's chat box" | The screenshot is on your clipboard: paste it with Ctrl+V |
| A captured window is blank or a splash screen | Windows suspends Store apps in the background: bring the window to the front first |
| "… is partly covered, so it can't be captured" | That window draws nothing for a normal capture, so the app would have to grab the screen, which would capture whatever covers it. Bring it to the front and try again |
| "The clipboard changed before pasting" | Something was copied while Claude was opening. Try again without copying in the meantime |
| Window capture fails for an app running as administrator | Windows blocks capturing elevated windows from a normal app |
| Mic does nothing with Whisper | Settings → Privacy & security → Microphone → allow desktop apps |
| Settings or log seem to be missing when run from a Claude Code terminal | Processes started inside Claude Desktop's MSIX container have AppData redirected to `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming`. Start the exe from Explorer instead |

## Build from source

Python 3.12:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m qeplus                 # run from source
.venv\Scripts\python -m qeplus --selftest      # check every component; results go to the log
powershell -ExecutionPolicy Bypass -File packaging\build.ps1   # dist\QuickEntryPlus.exe
```

`build.ps1` regenerates the icon, builds a single windowed exe with PyInstaller from
`packaging\QuickEntryPlus.spec` (version info from `packaging\version_info.txt`; the spec also
leaves out what QtWebEngine drags in but this app never uses), then runs the exe's `--selftest`
and fails if any check fails, including Guest mode's browser engine rendering a page. The self-test also confirms that Claude's pop-up window is still recognised, so a Claude
update that changes the pop-up shows up at build time. Claude creates that window the first time
the pop-up opens, so with Claude just started the check is skipped: open the pop-up once first.

Self-checks (each runs on its own; input is mocked wherever something would be typed or sent):

```powershell
.venv\Scripts\python tests\check_settings.py   # settings, tray helpers, pause
.venv\Scripts\python tests\check_hotkeys.py    # parsing, release-before-fire, conflicts
.venv\Scripts\python tests\check_voice.py      # real mic recording; real local Whisper on a spoken clip
.venv\Scripts\python tests\check_no_api.py     # no API SDK, no key read, no key reaches a CLI
.venv\Scripts\python tests\check_deliver.py    # the paste guard
.venv\Scripts\python tests\check_window.py     # window capture and screen-grab fallback
.venv\Scripts\python tests\check_fixes.py      # REVIEW.md fixes that can be driven (dims the screen briefly)
.venv\Scripts\python tests\check_askbar.py     # answer card: rendering, window, wiring (Claude mocked)
.venv\Scripts\python tests\check_motion.py     # dragging, remembered positions, animations
.venv\Scripts\python tests\check_shortcuts.py  # the two quick entries never mixed up (keys mocked)
.venv\Scripts\python tests\check_models.py     # Claude / Gemini switching (fake agy, no network)
.venv\Scripts\python tests\check_agy_live.py   # real agy: answers, sees a screenshot, refuses commands/writes/web
.venv\Scripts\python tests\check_engines.py    # engine checks, fallbacks, hand-offs, setup, Local (all mocked)
.venv\Scripts\python tests\check_guest.py      # Guest mode against a local test page (nothing sent)
.venv\Scripts\python tests\check_no_script.py  # nothing scripts or reads Duck.ai's page
.venv\Scripts\python tests\check_jobs.py       # background jobs (fake CLIs, no network)
.venv\Scripts\python tests\check_claude_cli.py # real Claude Code: stream, follow-up, resume, no orphans
.venv\Scripts\python tests\check_keys.py       # push-to-talk and double-tap logic, the real hook
.venv\Scripts\python tests\check_sessions.py   # recent sessions, including a real resume
.venv\Scripts\python tests\check_selection.py  # open Claude, ask about selection, clipboard chip
.venv\Scripts\python tests\check_review3.py    # fixes F-01..F-21 (fake Claude Code, no keys sent)
.venv\Scripts\python tests\check_review4.py    # the full-app review's fixes (no keys sent)
```

Checks that make the app use `tests\isolate.py`, so they never touch your settings, Recent,
pending screenshots or clipboard.

`spikes/` holds the probes used to work out how the pop-up behaves (inspector, focus, paste,
UI Automation) and the live end-to-end scripts. These send real keystrokes, so don't run them
while you're using another app. `spikes\smoke_exe.py` tests the installed exe. They aren't part
of the app. `spikes\out\` holds their screenshots, which include whatever was on your screen,
so don't share that folder.

## How it works

- **Detection** (`watcher.py`): `SetWinEventHook` for show, hide, move and foreground events. No
  polling: idle CPU measured at about 0.05% of one core. The pop-up is `claude.exe`'s
  `Chrome_WidgetWin_1` window titled "Claude" that is always-on-top, has no caption and isn't
  no-activate. Claude creates it once and shows and hides it. The window is 606×470 but mostly
  transparent; the visible bar is its top 56 px, which is what the toolbar lines up with.
- **Toolbar** (`toolbar.py`): a frameless Qt window with `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`,
  so clicks never move focus (verified: the pop-up closes when it loses focus). Colours, radius
  and border were sampled from screenshots of the pop-up, and everything is drawn as vectors so
  it's sharp at 100–200% scaling.
- **Screenshot** (`snip.py`): a dimmed overlay per screen; the region is grabbed after the overlay
  closes.
- **Window** (`capture.py`): `PrintWindow(PW_RENDERFULLCONTENT)`, cropped to the DWM frame. Falls
  back to a screen grab if the window draws nothing.
- **Delivery** (`deliver.py`, `uia.py`): Claude's own `claude://claude.ai/new?surface=chat` link,
  then the UI Automation check described above, then typing and Ctrl+V with `SendInput`.
- **Voice** (`voice.py`): `sounddevice` at 16 kHz mono, transcribed locally by `faster-whisper`
  (CTranslate2, CPU, int8) with voice-activity filtering so silence gives no words. The model is
  loaded once and kept. The mic is open only while recording.

Known limits: a screenshot selection can't span two monitors, and your clipboard isn't restored
after a capture.
