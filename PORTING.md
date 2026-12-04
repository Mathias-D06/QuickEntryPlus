# Porting Quick Entry Plus to macOS and Linux

Status: **plan agreed (grilled 2026-12-04), not implemented yet.** Based on main at 41ff1cb (1.6.1).
The numbered decisions (D1–D25) are listed in section 6.

## Summary

- **Claude Desktop runs on all three platforms now.** macOS: stable. Linux: an official beta
  since mid-2026, Ubuntu 22.04+ and Debian 12+ only. Both have quick entry. On Linux its hotkey
  works on X11 but is unreliable on Wayland.
- **On macOS the docked toolbar isn't needed.** Claude's own quick entry already takes
  screenshots, captures windows and dictates with Caps Lock: the three features the toolbar
  copies onto Windows.
- **On Linux under Wayland the docked toolbar can't be built.** No app can see or follow another
  app's window there.
- **What's built:** a **card edition** for macOS and Linux (D3):
  - the answer card with all four engines and the fallback chain
  - Duck.ai Guest mode and Recent
  - screenshots, window captures and dictation *into the card*
  - "ask about selection" on Linux (D17)
  - a tray or menu-bar icon, start at login, and a global hotkey
- **What stays Windows-only:** the pop-up watcher, the docked toolbar, push-to-talk, double-tap,
  and typing into Claude's pop-up.
- **Order and release** (D5, D9, D14):
  - Linux first, then an **experimental** Mac pre-release. Nobody here has a Mac.
  - One version and one release page for all three platforms.
  - Windows code paths behave exactly as today (D7).

## 1. What is Windows-only today, and what replaces it

The last column says whether the card edition needs the piece at all.

| Windows piece | Used for | macOS | Linux (X11 / Wayland) | Card edition |
|---|---|---|---|---|
| `win.py` `press`, `type_text` (SendInput) | typing into the pop-up, Ctrl+V, Win+H, Esc | (CGEventPost, not built) | (XTest on X11; nothing general on Wayland; not built) | **no** (D4: hand-off uses `?q=`) |
| `win.py` clipboard snapshot/restore, privacy formats | captures on the clipboard without history; restore after Ctrl+C | `QClipboard` + `org.nspasteboard.ConcealedType`/`TransientType` | `QClipboard` + `x-kde-passwordManagerHint: secret` | `put_on_clipboard` only; snapshot/restore Qt-based for `tests/isolate.py` |
| `win.py` window queries, `watcher.py` (SetWinEventHook) | finding and following the pop-up | (AX API, not built) | (EWMH on X11; impossible on Wayland; not built) | **no**: a null watcher that never fires |
| `uia.py` (UI Automation) | pop-up draft, new-chat check, selection | (AX, not built) | PRIMARY selection through `QClipboard.Mode.Selection` (D17) | selection on Linux only |
| `hotkeys.py` (RegisterHotKey) | Alt+S/W/M while the pop-up is open; the always-on card hotkey | Carbon `RegisterEventHotKey` via ctypes, no permission; ⌃⌥⇧Space (D19) | `QuickEntryPlus --ask` + a desktop custom shortcut; `XGrabKey` on X11; no portal in v1 (D6) | **card hotkey only** |
| `keyhook.py`, `SessionWatch` | push-to-talk, double-tap, lock/sleep reset | not built | not built | **no** (`KeyLogic` stays importable) |
| `capture.py` (GDI), `snip.py` (Qt overlay) | window capture, region screenshot | `screencapture -i` (region), `-iw` (window, picked by you) (D21) | X11: the existing overlay and `grabWindow`. Wayland session: the Screenshot portal's own dialog, over QtDBus (D21). Decided by `$XDG_SESSION_TYPE`, not Qt's platform: under XWayland `grabWindow` sees native Wayland windows as black | **yes** |
| `voice.py` | dictation | works; Info.plist needs `NSMicrophoneUsageDescription` | works; bundle `libportaudio.so.2` (the Linux wheel doesn't include it) | **yes**, without the `windows` (Win+H) voice engine |
| `claude_cli.py` job object, `CREATE_NO_WINDOW` | engines die with the app | process group killed on quit; a crash can leave orphans (D24, `shortcut:` comment) | process group + `PR_SET_PDEATHSIG` | **yes** |
| `find_cli` / `find_agy` / `find_ollama` | locating engines | `shutil.which` + `~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin` (Finder gives a bare `PATH`) | `shutil.which` + `~/.local/bin` | **yes**; `agy` installs to `~/.local/bin` on both |
| `engines.open_terminal` | sign-in windows | `open -a Terminal x.command` | `x-terminal-emulator -e` / `gnome-terminal --` / `konsole -e` | **yes** |
| `guest.mic_blocked_by_windows` (winreg) | explaining a blocked mic | False (macOS asks by itself) | False | **yes** |
| `toolbar.py` reduced-motion check | animations | `NSWorkspace.accessibilityDisplayShouldReduceMotion` | `gsettings … enable-animations` | **yes** |
| `askbar.py` native event filter (`wt.MSG`) | Windows messages | guarded | guarded | **yes** |
| `tray.py` mutex, Startup `.lnk` | single instance; start at login | `QLocalServer` (also carries `--ask`); `~/Library/LaunchAgents/*.plist`; menu bar only, `LSUIElement` (D18) | `QLocalServer`; `~/.config/autostart/*.desktop`; no tray → first-start note + `--quit`/`--settings` (D23) | **yes** |
| `%APPDATA%\QuickEntryPlus` | all app files | `~/Library/Application Support/QuickEntryPlus` | `~/.config/QuickEntryPlus`, everything in one folder (D20) | **yes** |
| `os.startfile`, Claude's Start menu entry, `claude://` | URLs, start Claude, hand-off | `QDesktopServices.openUrl`; `open -b <bundle id>`; `claude://claude.ai/new?q=` | `xdg-open`; the same `?q=` link | **yes** (D4) |
| PowerToys check | double-tap warning | n/a | n/a | n/a |
| `build.ps1` + spec | release | `.app` (onedir + BUNDLE), `.icns`, `.dmg` through `hdiutil`, ad-hoc signed | onedir → `tar.gz` | **yes** |
| `requirements.txt` (`pywin32`, `comtypes`) | | `; sys_platform == "win32"` markers | same | **yes** |

**Hand-off to Claude Desktop (D4).** The question opens pre-filled in a new chat through the
official `claude://claude.ai/new?q=<text>` link (up to about 14,000 characters), and you press
Enter yourself. Screenshots go on the clipboard with a "press ⌘V / Ctrl+V" note. Nothing is
typed into Claude for you, so no Accessibility permission is needed. Where Claude Desktop isn't
installed, that step is skipped and the chain goes on to the browser.

**Wayland (D12).** The app runs through XWayland (`QT_QPA_PLATFORM=xcb`) by default so the card
can place itself and stay on top. Setting the variable yourself overrides it.

**Duck.ai without a sandbox (D13).** If QtWebEngine's Chromium sandbox can't start (Ubuntu 23.10+
restricts unprivileged user namespaces), Duck.ai is unavailable with a note in the card, and the
fallback chain skips it. It never runs with `--no-sandbox`.

## 2. Facts the plan rests on

1. **macOS quick entry**: double-tap Option by default (Option+Space or custom). It already
   captures screenshots and windows (Screen Recording permission) and dictates with Caps Lock.
   [support.claude.com](https://support.claude.com/en/articles/12626668-use-quick-entry-with-claude-desktop-on-mac)
2. **Linux Claude Desktop**:
   - Official beta since late June / July 2026 (sources disagree on the date): Ubuntu 22.04+ /
     Debian 12+, x86_64 and arm64, installed from Anthropic's apt repository.
   - No dictation.
   - Quick entry's hotkey works on X11; Wayland needs the GlobalShortcuts portal, with open
     GNOME bugs.
   - Screenshot support in Linux quick entry: not found.
   - These are secondary sources: [alphasignal](https://alphasignal.ai/news/anthropic-finally-ships-claude-desktop-for-linux-ending-community-workarounds),
     [theaicareerlab](https://theaicareerlab.com/blog/claude-desktop-linux-launch-2026),
     [claudeissues 89160](https://claudeissues.com/issue/89160-claude-desktop-linux-official-apt-package-quick-entry-global-shortcut-fails-when),
     [claudeissues 77810](https://claudeissues.com/issue/77810-bug-quick-entry-global-hotkey-cannot-be-configured-on-gnome-wayland-ubuntu-short).
3. **Prefilled deep link**: `claude://claude.ai/new?q=` fills the prompt for review, truncated
   at about 14,000 characters. [support.claude.com](https://support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link)
4. **agy on macOS and Linux**: Google's install script puts it in `~/.local/bin/agy`; Homebrew
   cask on Mac. [antigravity.google](https://antigravity.google/docs/cli/install)
5. **ctranslate2** has macOS arm64 and x86_64 wheels, and manylinux x86_64 and aarch64 wheels.
   [PyPI](https://pypi.org/project/ctranslate2)
6. **The repository is public**, so GitHub Actions (including macOS runners) is free for it.
7. **WSL isn't installed on this PC.** You'll install WSL2 + Ubuntu 24.04 before phase 2 (D16).

## 3. Structure

```
qeplus/platform/__init__.py   picks the module by sys.platform; CAN = {...} capability set
qeplus/platform/windows.py    re-exports today's win/uia/watcher/hotkeys/keyhook/capture, plus
                              named wrappers for the 28 direct user32 calls in app.py
qeplus/platform/posix.py      shared by mac and linux: process groups + kill on quit, which()
                              with extra dirs, open_url, QLocalServer single instance + --ask,
                              --quit, --settings
qeplus/platform/mac.py        Carbon hotkey, screencapture, LaunchAgent, reduce motion, paths
qeplus/platform/linux.py      XGrabKey, portal or Qt screenshot, PRIMARY selection, autostart
                              .desktop, PR_SET_PDEATHSIG, terminal, paths, XWayland default
```

What changes in existing files (D7):
- **Windows modules** (`win.py`, `uia.py`, `watcher.py`, `keyhook.py`, `hotkeys.py`,
  `capture.py`): logic unchanged. Only the ctypes/comtypes setup at module level goes under
  `if sys.platform == "win32":`, so the pure parts still import (`settings.py` imports
  `hotkeys.parse` and `keyhook.ptt_vk`).
- **`app.py`**: imports come from `qeplus.platform`, and each feature checks `CAN`. On Mac and
  Linux the null `PopupWatcher` never emits `shown`, so one shared `App` class covers every
  platform.
- **Engines** (`claude_cli.py`, `ollama_cli.py`, `agy_cli.py`, `engines.py`): process
  containment and `creationflags` go through the platform module.
- **`settings.py`, `tray.py`, `guest.py`**: one platform call each.
- **Settings on Mac and Linux**: the defaults leave out the toolbar hotkeys, push-to-talk and
  the `windows` voice engine, and validation explains why if you set them.
- **On Mac** (D19): the card's own shortcuts follow Qt's convention, so "Ctrl" means ⌘.

No new dependencies. Carbon, `prctl` and libX11 are reached with ctypes, and the portals with
QtDBus.

## 4. Build, release, tests

**Release flow (D14, D15, D22).**
- **Windows** stays a local build with `packaging/build.ps1`.
- **CI**: pushing a `v*` tag runs `.github/workflows/release.yml`.
  - **Linux** builds on `ubuntu-22.04`: `QuickEntryPlus-<ver>-linux-x86_64.tar.gz`, x86_64
    only (D10, D11).
  - **macOS** builds on `macos-14`: the experimental `QuickEntryPlus-<ver>-macos-arm64.dmg`
    (D9, D18).
  - Each build runs `--selftest` and the portable checks.
  - The workflow then creates a **draft** release with both files and their `SHA256SUMS.txt`.
- **You** add the Windows zip and its checksum, then publish.
- **README**: one, with a section per OS. The Mac section says plainly that the build is
  untested on real hardware and ad-hoc signed. To open it the first time, use System Settings →
  Privacy & Security → **Open Anyway**. Each upgrade asks for Screen Recording and Microphone
  permission again.

**Signing (D9).** Ad-hoc only. Pay for a Developer ID and notarisation only once a Mac tester
confirms the build works.

**`--selftest`** has a per-platform check list:
- **Every platform**: web engine (on Linux this also reports whether the sandbox works),
  whisper, icon, settings, claude code, startup entry (in a temporary folder).
- **Windows only, unchanged**: ui automation, pop-up detection, GDI screen capture.
- **Mac and Linux**: the capture tool exists, single instance with `--ask`, hotkey registration.
- **Microphone**: reports *skip*, not *fail*, when there is no input device (CI runners).
- **In CI**: Linux runs under `xvfb-run`; Mac in the runner's session, with no permissions granted.

**`tests/check_*.py`.**
- `isolate.py` gets a Qt-based clipboard snapshot off Windows.
- **Windows-only checks** print `SKIP (Windows only)` elsewhere: `check_keys`, `check_hotkeys`,
  `check_window`, `check_selection`, `check_shortcuts`, `check_deliver`, `check_no_script`,
  `check_review3`, `check_review4`.
- **Run on all three**: `check_claude_cli`, `check_no_api`, `check_sessions`, `check_settings`,
  `check_motion`, `check_askbar`, `check_guest`, `check_engines`, `check_models`, `check_voice`.
  Where they patch `qapp.press` or `qapp.user32` today, they move to the platform module's patch
  points.
- **New**: `check_platform.py` covers paths, `which()`, process-group kill, `--ask`/`--quit`
  IPC, the autostart file and PRIMARY selection.
- **Rule**: on Windows, every existing check and `build.ps1` pass unchanged before each merge.

## 5. Phases

1. **Base (Windows-neutral)**: branch `feature/cross-platform-base`, its own PR (D8). Its first
   commit is this file (D25). It adds the import guards, the `requirements.txt` markers, and a
   CI job that imports the app on Linux and macOS.
   - Done when every Windows check and `build.ps1` pass as before, and
     `python -c "import qeplus.app"` works on Linux and macOS in CI.
   - The `qeplus/platform/` module and the routing of app.py's `user32` calls move to phase 2.
     Each call is routed when Linux code first reaches it; a wrapper with only one
     implementation would just be indirection.
2. **Linux card edition**: branch `feature/linux`, tested in WSL2 (you install it) and in CI.
   It adds `qeplus/platform/` and routes the `user32` calls that the card edition reaches.
3. **Experimental Mac card edition**: branch `feature/mac`, built and self-tested in CI only.
4. **Release workflow + README**: then the first three-platform release, 1.7.0.

### Phase 2 as built: where it differs from the table above

- **Engines after a crash:** no `PR_SET_PDEATHSIG`. It fires when the *thread* that started a
  process ends, and engines are started from short-lived threads. Process groups are killed on
  quit. After a crash, the warm sessions end by themselves at stdin's EOF, and the checks have
  timeouts.
- **Global hotkey:** `XGrabKey` (`qeplus/platform/x11keys.py`) only in X11 sessions. Under
  Wayland, XWayland would deliver grabbed keys only while one of its own windows has focus, so
  nothing is grabbed there and `QuickEntryPlus --ask` from a desktop shortcut does the job. A
  one-time note on first start says how. `open_claude_hotkey` stays Windows-only: it focuses
  Claude's main window.
- **Duck.ai's sandbox (D13):** no probe. Chromium refuses to run a page without its sandbox, so
  the existing "Duck.ai couldn't load" path covers it, and `--no-sandbox` is never passed.
- **Duck.ai's theme:** on Linux, QtWebEngine ignores `--force-dark-mode` and follows the
  desktop's own light or dark theme.
- **Dragging the bar:** no message marks the end of a move, so a drag ends after 300 ms
  without movement. The bar then settles and its position is remembered.

## 6. Decisions (grilling, 2026-12-04)

| # | Decision |
|---|---|
| D1 | Mac and Linux builds are public GitHub releases, like Windows |
| D2 | No Mac available for testing; Linux is tested in WSL |
| D3 | Card edition only outside Windows; no docked toolbar on Mac or Linux, X11 included |
| D4 | Hand-off: `claude://claude.ai/new?q=` for text; screenshots on the clipboard with a note; no key-sending |
| D5 | Linux first, then Mac |
| D6 | Linux card hotkey: `--ask` + desktop shortcut, `XGrabKey` on X11, no portal in v1 |
| D7 | Small guards and helpers in Windows files; one shared `App` |
| D8 | Phase 1 is its own PR, merged before any platform code |
| D9 | Mac: built in CI, experimental ad-hoc-signed pre-release; signing decided after a tester reports |
| D10 | Linux x86_64 only for now |
| D11 | Linux download: `tar.gz` + `SHA256SUMS.txt` |
| D12 | Wayland sessions run through XWayland by default, overridable |
| D13 | Duck.ai off when the Chromium sandbox can't start; never `--no-sandbox` |
| D14 | One version, one release page, one README with per-OS sections |
| D15 | Windows stays a local build; CI builds and tests Linux and Mac |
| D16 | You install WSL2 + Ubuntu 24.04 for hands-on Linux tests |
| D17 | Linux gets "ask about selection" through the PRIMARY selection |
| D18 | Mac: menu bar only (`LSUIElement`), Apple Silicon only |
| D19 | Mac: in-card shortcuts use ⌘ (Qt's default); global hotkey ⌃⌥⇧Space |
| D20 | Linux: all app files in `~/.config/QuickEntryPlus` |
| D21 | Captures: `screencapture -i`/`-iw` on Mac; overlay on X11; Screenshot portal on Wayland |
| D22 | A version tag builds Linux and Mac into a draft release; you add the Windows zip and publish |
| D23 | Linux with no tray: first-start note + `--quit` and `--settings` |
| D24 | Mac: a crash may leave engine processes running; accepted, with a `shortcut:` comment |
| D25 | This file is committed as the first commit of the phase 1 PR |
