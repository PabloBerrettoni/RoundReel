# RoundReel

**Your best Counter-Strike 2 moments, turned into ready-to-post clips.**

RoundReel automatically records your CS2 matches (Competitive, Premier, FACEIT and Wingman 2v2), detects your kills through Game State Integration, cuts the highlights, renders them in 9:16 or 16:9 (1080p, 720p or 480p), and helps you publish them to TikTok, Instagram and YouTube Shorts.

> **It never runs on its own.** RoundReel does not start with Windows or hook CS2's launch. Open it when you want to use it; it records while open.

*Read this in [Spanish](README.es.md).*

---

## Download and use (Windows)

1. Download **`RoundReel.exe`** from [Releases](https://github.com/PabloBerrettoni/RoundReel/releases).
2. Requirements:
   - Windows 10/11 64-bit.
   - **Counter-Strike 2** (Steam).
   - No OBS Studio installation needed: on first launch RoundReel downloads its own **portable OBS** (~230 MB, internet required once) into its own folder and runs it with isolated config. Your personal OBS installation/settings (if any) are not touched or required. Set `[obs] managed = false` in `config.toml` to use an installed OBS instead.
   - No Python, ffmpeg or installer needed: everything else is bundled in the `.exe`.
3. **First run:** double-click `RoundReel.exe`.
   - Shows the portable OBS download/setup progress (usually under a minute) and downloads it automatically. Wait until it says "Portable OBS ready".
   - Detects CS2 and installs the Game State Integration config into its `cfg` folder (`gamestate_integration_roundreel.cfg`).
   - If Windows SmartScreen warns that the `.exe` is unsigned, choose **More info → Run anyway** (the code is open source; you can build it yourself).
4. Open CS2 and play a **Competitive**, **Premier**, **FACEIT** or **Wingman (2v2)** match. While RoundReel is open it records automatically (launches OBS with its dedicated profile and closes it when the match ends). Community servers, workshop maps, Deathmatch, Casual, Arms Race, Gun Game, etc. can be enabled with two toggles in Settings.
5. Clips appear in the app **after each completed round** while you keep playing (the final round is added when the match ends). Select one (or several: **Shift+click** for a range, **Ctrl+click** to toggle) and:
   - **Play** or double-click: choose audio (game / microphone / mix / + music) and format (Vertical 9:16 or PC 16:9).
   - **Delete**: press **Supr (Delete)** to remove the selected clips, right-click a clip to delete it, or use the Delete button (confirmation required).
   - **✂️ Cut to highlights**: keeps only the seconds around each kill, with continuous audio across cuts.
   - **Upload to TikTok**: use **Open TikTok Studio (PC)** to publish from your PC with no API setup (it copies the title and shows the clip in Explorer to drag in), or connect the API for direct posting.
   - **Upload to Instagram**: direct Reels publishing via the optional Instagram Graph API (see [`docs/PUBLICAR.md`](docs/PUBLICAR.md)), or **Open Instagram (PC)** to copy the title, open Instagram in your browser and reveal the clip in Explorer for a manual upload (works without API and when Meta blocks the developer account).
   - **YouTube Shorts**: direct upload via YouTube Data API v3 (optional, see [`docs/PUBLICAR.md`](docs/PUBLICAR.md)). Vertical 9:16 clips work best.
   - The ⚙️ gear opens Settings: language, microphone selection, **Video capture** (Game Capture, Window Capture or Display Capture), **Clip resolution** (1080p / 720p / 480p), recording toggles (**Community servers**, **Workshop maps, Deathmatch, etc.**), **Render clips while CS2 is running** (off by default to protect FPS), **Open clips folder** button and the storage limit for clips (oldest clips are deleted automatically when over the limit).

### Update notification

At startup RoundReel checks GitHub Releases once (cached server-side). If a newer version exists, a green **⬇ Update available: vX.Y.Z** chip appears in the top bar; clicking it opens the release page. Nothing is downloaded or installed automatically and there is no background polling.

### AI agents & MCP

If you are using a desktop AI agent (OpenCode, Claude Code, Cursor, Codex, etc.) to configure or drive RoundReel, point it to [`AGENTS.md`](AGENTS.md). It documents the local HTTP API, credential setup flows, config paths, safe limits and clip/publish workflows. A remote chat assistant without local shell/browser access cannot operate the app.

RoundReel also exposes a **local MCP server** at `http://127.0.0.1:8765/mcp` (Streamable HTTP, stateless, no extra process/thread, lazy-loaded) for AI clients that support MCP: `get_status`, `list_clips`, `render_clip`, `toggle_highlight`, `set_caption`, `generate_title`, `publish_clip`, `open_tiktok_studio`, `get_settings`, `update_settings`, `configure_ai`. Heavy tools refuse to run while CS2 is active unless **Render clips while CS2 is running** is enabled, so gameplay is not affected by default.

### Language

English is the default language. You can switch to **Español** or **Português (Brasil)** in **Settings (⚙️) → Language**, or set `language = "es"` / `"pt"` under `[app]` in `config.toml`. This changes the whole UI, status messages, tray menu/notifications, platform statuses and the built-in/AI title generator language.

### Accounts & AI credentials (optional)

You do **not** need any API keys or credentials to use RoundReel or to publish with **Open TikTok Studio (PC)**. If you want automatic API posting or AI-generated titles, click the **key icon** in the top bar (**Accounts & AI**):

- **AI titles**: API base URL, model and API key for any OpenAI-compatible Chat Completions endpoint. Leave all fields empty to use the built-in local clickbait title generator (English or Spanish, matching the app language). The key is stored only in this PC's app data folder and is never shown again after saving.
- **TikTok API (optional)**: Client Key, Client Secret, Redirect URI (must match your app at developers.tiktok.com), and posting mode (direct post with an audited app, or inbox drafts). Click **Connect TikTok** → log in to TikTok in the browser → paste the full redirect URL back → **Finish connection**. Tokens are saved locally and refreshed automatically.
- **Instagram Graph API (optional)**: Meta App ID, Meta App Secret, a User access token from Graph API Explorer and an optional Facebook Page ID (auto-detected if empty) → **Connect Instagram**. Requires an Instagram Creator/Business account linked to a Facebook Page and your own Meta app. Step-by-step guide: [`docs/PUBLICAR.md`](docs/PUBLICAR.md).
- **YouTube Shorts (optional)**: Google OAuth Client ID, Client Secret, Authorized redirect URI (must match Google Cloud, default `http://localhost:8765/oauth/youtube/callback`) and default privacy (Public / Unlisted / Private) → **Connect YouTube**. Requires a Google Cloud project with YouTube Data API v3 enabled and an OAuth 2.0 Client ID (Web application). See [`docs/PUBLICAR.md`](docs/PUBLICAR.md).

All secrets are stored only on your PC (`data\secrets\` in portable mode, `%LOCALAPPDATA%\RoundReel\data\secrets` by default) and are never committed to the repository or bundled in the `.exe`. The local API only returns whether a credential is configured, never the secret itself.

### Where RoundReel stores files

The `.exe` is portable (a single file). Defaults:

| What | Location |
| --- | --- |
| Settings, logs, library, tokens | `%LOCALAPPDATA%\RoundReel\data` |
| Optional config file | `%LOCALAPPDATA%\RoundReel\config.toml` |
| Managed portable OBS (downloaded automatically) | `%LOCALAPPDATA%\RoundReel\obs-portable` |
| Match recordings | `Videos\RoundReel\sessions` |
| Rendered clips + thumbnails | `Videos\RoundReel\clips` |

**Full portable mode (USB stick / own folder):** put `config.toml`, a `data` folder, or an empty `portable.flag` next to `RoundReel.exe`. Everything is then stored next to the `.exe`. Copy `config.example.toml` to `config.toml` to override the media folder or any other option.

### System tray

- The window's **X** button hides RoundReel in the system tray (near the clock) and keeps recording.
- Click the orange icon to reopen the window.
- Right-click → *Open RoundReel*, *Open clips folder*, *Exit (stop recording)*.
- Opening the desktop shortcut again while RoundReel is already running just shows the window.

### Troubleshooting

- **Portable OBS download fails**: RoundReel retries on the next launch and falls back to an installed OBS if available. Check your internet connection (GitHub) and free disk space (~600 MB extracted). For legacy mode with an installed OBS, set `[obs] managed = false` and optionally `exe = "..."` in `config.toml`.
- **“OBS is open and the RoundReel profile is not configured yet”**: only relevant in legacy `managed = false` mode or if the managed OBS was left open with an incomplete config; close OBS completely and reopen RoundReel once.
- **No game data / not recording**: restart CS2 after the first RoundReel run (CS2 reads the GSI config at startup). RoundReel verifies every 10 seconds (and immediately when CS2 starts) that `gamestate_integration_roundreel.cfg` points to its own port/token and repairs it automatically if it is missing or changed by another tool. If CS2 is open and no game data arrives for 12 seconds, RoundReel shows a red banner + Windows tray notification telling you to restart CS2; it never fails silently. Check that `gamestate_integration_roundreel.cfg` exists in `...\Counter-Strike Global Offensive\game\csgo\cfg\`. RoundReel searches Steam libraries (registry, `libraryfolders.vdf`, `appmanifest_730.acf`, fixed drives and the running `cs2.exe` path); if your CS2 is somewhere else, set `[capture] cs2_dir = "..."` in `config.toml` (an explicit `cs2_dir` is authoritative and never falls back to another install; isolated profiles with `ROUNDREEL_HOME` only touch CS2 when `cs2_dir` is set explicitly).
- **Clips come out black**: OBS Game Capture failed to capture the game (common with fullscreen-exclusive, elevated CS2 or some GPU/driver combos). Open **Settings (⚙️) → Video capture** and choose **Window Capture** or **Display Capture**, close OBS and reopen RoundReel. RoundReel also detects a completely black recording and automatically switches to Display Capture for the next match.
- **OBS keeps closing/restarting after each round**: fixed in v0.3.0 — CS2 sometimes sends GSI payloads without player stats and RoundReel was ending the session. Now the session stays alive; update via the update chip/release page if you use an older version.
- **Microphone not captured**: fixed in v0.4.0 — the default "Game + Microphone" mix was dropping the mic because of a ducking filter bug; now both tracks are really mixed. Check Settings (⚙️) → **Microphone for clips** → choose your device → Save (close OBS and reopen RoundReel if OBS is open). Also check the headset's physical mute button and Windows input level.
- **Could not write the GSI config**: if Steam is under `Program Files`, run RoundReel as administrator once or copy the `.cfg` manually (the log shows the exact path).
- **Clip won't play / render**: if CS2 is running, RoundReel pauses rendering so it doesn't hurt your FPS; close CS2, wait for the match to end, or enable **Settings (⚙️) → Render clips while CS2 is running**.
- **Full log**: `%LOCALAPPDATA%\RoundReel\data\logs\clipper.log`.

---

## Features

- Self-contained: RoundReel downloads and manages its own portable OBS with isolated config/scenes/WebSocket (no OBS installation or setup by the user). Existing personal OBS installs are ignored by default.
- Automatic recording for valid matches (Competitive / Premier / FACEIT / Wingman 2v2 on real maps); optional Settings toggles for community servers and for workshop maps, Deathmatch, Casual, Arms Race, Gun Game, etc.
- Kill detection via GSI (headshots, weapons, rounds, smoke, flashes, health) with one clip per round containing all its kills.
- Separate game and microphone audio tracks, real mix with automatic ducking, optional background music.
- Multi-select clips (Shift+click, Ctrl+click), delete with Supr or right-click (with confirmation).
- On-demand rendering with GPU encoders (AMD AMF / NVIDIA NVENC / Intel QSV) and CPU fallback (`libx264`), selectable 1080p / 720p / 480p in vertical or horizontal, `+faststart`; optional in-game rendering while CS2 is open.
- Highlight cut per kill with continuous audio between segments.
- Clip-aware titles: built-in clickbaiter generator (English or Argentinian Spanish) plus optional OpenAI-compatible AI.
- Configurable clip storage quota and recording retention.
- Publishing: TikTok Studio on PC without API; official TikTok/Instagram/YouTube Shorts APIs optional.
- Update notification when a newer GitHub release exists (manual click-to-download).

## Development from source

Requires Python 3.11+ on Windows.

```powershell
pip install -r requirements.txt
# ffmpeg.exe and ffprobe.exe go into .\bin (not tracked by git because of size)
python -m clipper app        # open the app
python -m clipper doctor     # diagnostics
python -m unittest discover -s tests
```

Build the portable `.exe`:

```powershell
pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
# result: dist\RoundReel.exe
```

## Publishing guide

See [`docs/PUBLICAR.md`](docs/PUBLICAR.md) (English) / [`docs/PUBLICAR.es.md`](docs/PUBLICAR.es.md) (Español).

## License

MIT — see [`LICENSE`](LICENSE). RoundReel is not affiliated with Valve, OBS Studio, TikTok, Meta or Google/YouTube. Counter-Strike is a trademark of Valve Corporation. The `.exe` bundles FFmpeg/ffprobe under their own license (see [ffmpeg.org/legal.html](https://ffmpeg.org/legal.html)).
