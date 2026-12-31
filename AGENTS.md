# RoundReel — guide for AI agents

RoundReel is a Windows desktop app that records Counter-Strike 2 matches through OBS Studio, detects kills via CS2 Game State Integration, cuts/renders highlight clips (9:16 or 16:9) and publishes them to TikTok/Instagram. It exposes a **local, unauthenticated HTTP API** on `http://127.0.0.1:8765` and stores plain JSON/TOML files, so a desktop AI agent with shell/file access can configure and drive it.

If you are an AI agent asked to install, configure or use RoundReel on a user's PC, follow this file.

## What you can do vs. what needs a human

**You can automate:**
- Launch the app, wait for `GET /api/ping`, read logs and state.
- Configure language, microphone, storage limit, AI title credentials via the local API.
- Set up TikTok/Instagram API credentials *up to the OAuth/consent step*; complete token exchange after the human provides the redirected URL or access token.
- List clips, render variants, toggle highlight cuts, edit captions, generate titles, queue uploads or open TikTok Studio.
- Edit `config.toml` / `overrides.json` for advanced options (with the app closed).

**A human (or an agent with real browser + OS control and the user's consent) is still needed to:**
- Own/install Counter-Strike 2. OBS Studio is **not** required anymore: RoundReel downloads and runs its own portable OBS with isolated config (legacy installed-OBS mode remains with `[obs] managed = false`).
- Play CS2 matches (recording only happens while CS2 is playing and RoundReel is open).
- Complete TikTok login/authorization in the browser and the Meta Graph API Explorer token flow.
- Drag a clip into TikTok Studio if using `Open TikTok Studio (PC)` without the TikTok API.
- Approve Windows SmartScreen / UAC prompts and log into accounts.

**Rules:**
- Never print, copy into the repo or expose in chat any API keys, tokens, `data/secrets/*`, or personal info from `config.toml`.
- Do not publish/upload/delete clips without explicit user confirmation.
- Do not add RoundReel or anything else to Windows startup.
- Keep the user's existing clips unless they asked to modify them.

## Requirements & launch

- Windows 10/11 64-bit, CS2 installed. No OBS Studio installation needed: first launch downloads the official portable OBS ZIP (~236 MB) into the managed folder (internet once; extracted ~600 MB). Legacy mode `[obs] managed = false` uses an installed OBS and requires OBS closed during setup.
- Portable release: `RoundReel.exe` from https://github.com/PabloBerrettoni/RoundReel/releases (no Python/ffmpeg/installer needed).
- Source checkout: `pip install -r requirements.txt`, place `ffmpeg.exe`/`ffprobe.exe` in `bin/`, then `python -m clipper app`.

Start the app and wait for the API:

```powershell
# Portable exe (run from a shell / Start-Process)
Start-Process -FilePath "C:\path\to\RoundReel.exe"
# Source checkout
python -m clipper app
# Wait until ready (loop a few seconds)
Invoke-RestMethod "http://127.0.0.1:8765/api/ping"
```

The app is single-instance. Ports `8765` (dashboard/API) and `32123` (CS2 GSI) must be free. A desktop window opens; closing with X hides it to the tray and keeps recording.

### Where data lives

Portable mode is active if `config.toml`, a `data\` folder, or `portable.flag` sits next to `RoundReel.exe`; everything then lives beside the exe. Otherwise:

| What | Path |
| --- | --- |
| Data (library, logs, overrides, secrets) | `%LOCALAPPDATA%\RoundReel\data` |
| Optional config | `%LOCALAPPDATA%\RoundReel\config.toml` |
| Recordings | `%USERPROFILE%\Videos\RoundReel\sessions` |
| Rendered clips + thumbnails | `%USERPROFILE%\Videos\RoundReel\clips` |
| Managed portable OBS (auto-downloaded, portable mode config inside) | `%LOCALAPPDATA%\RoundReel\obs-portable` |
| Log | `<data>\logs\clipper.log` |

Source checkout defaults to `<project>\data` and `config.toml` in the project root (managed OBS still goes to `%LOCALAPPDATA%\RoundReel\obs-portable` to keep OneDrive clean). Environment overrides: `ROUNDREEL_HOME` (runtime root; managed OBS under `<home>\obs-portable`), `ROUNDREEL_DATA_DIR`, `ROUNDREEL_OBS_DIR` (explicit managed OBS folder).

### Automatic setup on app launch

On launch RoundReel tries to:
1. Prepare managed portable OBS (`obs.managed = true` default): if `bin\64bit\obs64.exe` is missing, a background thread downloads/extracts `OBS-Studio-*-Windows-x64.zip` (progress exposed as `engine.obs_setup` while `active: true`; session start is paused meanwhile). It writes `portable_mode.txt`, launches OBS with `--portable --disable-updater` from `bin\64bit`, and uses isolated config in `<obs-portable>\config\obs-studio` (WebSocket picks a free port starting at 4456; `obs_config.set_obs_config_dir()` redirects all config helpers). A user's own `obs64.exe` is ignored. On download failure it falls back to an installed OBS (`auto_prepare(force_system_obs=True)`, legacy `%APPDATA%\obs-studio`).
2. Write the CS2 GSI config `...\Counter-Strike Global Offensive\game\csgo\cfg\gamestate_integration_roundreel.cfg`.
3. Create its own OBS profile/scene (`RoundReel`) and enable OBS WebSocket. In legacy `obs.managed = false` mode this happens only while OBS is closed; in managed mode the isolated portable config is configured directly.

If legacy OBS is open when the app starts, `GET /api/state` shows the reason in `engine.obs_error` (or the log). Ask the user to close OBS completely and restart RoundReel. After the GSI config is first installed, CS2 must be restarted once to load it. Check status with:

```powershell
(Invoke-RestMethod "http://127.0.0.1:8765/api/state").engine
```

## Local HTTP API

Base URL: `http://127.0.0.1:8765`. JSON in/out, no authentication (localhost only). Always poll state instead of guessing; API is backed by `clipper/dashboard.py`.

| Method & path | Body / notes |
| --- | --- |
| `GET /api/ping` | `{ok, app}` liveness. |
| `GET /api/state` | Full state: `app`, `version`, `language`, `capture_mode`, `resolution`, `render_in_game`, `record_community`, `record_extra`, `engine` (OBS/CS2/recording status + errors), `clips[]` (id, caption, variants, render_state, post_results…), `platforms`, `worker`, `quota`, `defaults`. |
| `GET /api/i18n?lang=en\|es` | Locale messages (English default, Spanish available). |
| `GET /api/mics` | Input devices (`devices[]` IDs/names, `selected`, `obs_running`). |
| `GET /api/integrations` | Non-secret view of AI/TikTok/Instagram/YouTube config and platform status. **Never returns keys/secrets**, only booleans such as `has_key`, `has_secret`, `has_token`. |
| `GET /api/update` | Checks latest GitHub release (cached in memory ~6 h, only on request): `{current, latest, update_available, html_url, download_url}`. |
| `POST /api/settings` | Any subset of `{max_total_gb: number, mic_device_id: "default"\|endpointId, capture_mode: "game"\|"window"\|"display", resolution: "1080p"\|"720p"\|"480p", render_in_game: bool, record_community: bool, record_extra: bool, language: "en"\|"es"\|"pt"}`. Mic/capture changes apply immediately if OBS is closed; otherwise response flags `mic_needs_obs_restart` / `capture_needs_obs_restart: true` → tell user to close OBS and relaunch app. Recording toggles apply live to incoming GSI payloads. |
| `POST /api/clips/delete` | `{ids: string[]}`. Permanently deletes several clips + rendered files (used by multi-select/Supr/right-click). Confirm with user first. |
| `POST /api/open_folder` | `{folder: "clips"\|"media"\|"sessions"\|"data"}` (default `clips`). Opens that folder in Windows Explorer. |
| `POST /mcp` | Local MCP server (Streamable HTTP, stateless). See the MCP section below. |
| `POST /api/integrations/ai` | `{api_base, model, api_key?, clear_key?}`. `api_base` empty or http(s); blank `api_key` keeps the stored key. Leave all empty to use the built-in local title generator. |
| `POST /api/auth/tiktok/start` | `{client_key?, client_secret?, redirect_uri?, mode?: "direct"\|"inbox"}` (blank fields reuse saved values). Saves app credentials and opens the TikTok login URL in the browser; returns `{auth_url, redirect_uri, opened}`. |
| `POST /api/auth/tiktok/complete` | `{redirect: "<full redirect URL or code>"}`. The human logs in at `auth_url` and supplies the redirected URL; this exchanges the code and saves tokens. Pending login expires in ~20 min. |
| `POST /api/auth/instagram` | `{app_id?, app_secret?, token, page_id?}`. `token` is a Graph API Explorer user token; RoundReel exchanges it for a long-lived token and finds the linked Facebook Page + IG account. Blank app id/secret reuse saved values. |
| `POST /api/auth/youtube/start` | `{client_id?, client_secret?, redirect_uri?, privacy_status?}`. Saves Google OAuth app credentials (default redirect `http://localhost:8765/oauth/youtube/callback`) and opens Google consent; returns `{auth_url, redirect_uri, opened}`. |
| `POST /api/auth/youtube/complete` | `{redirect: "<full redirect URL or code>"}`. Exchanges Google's code for tokens and fetches the channel title. |
| `GET /oauth/youtube/callback` | Browser landing page after Google consent; shows instructions to copy the full URL into the modal (keeps `code=...` in the address bar). |
| `POST /api/update/open` | Opens the latest release/update URL in the browser. |
| `POST /api/clip/{id}/preview` | `{format: "vertical"\|"horizontal", audio: "game"\|"mic"\|"mix"\|"mix_music", retry?}`. Returns `{ready, url}` if rendered, or queues rendering. **Blocked if CS2 is running** (returns error telling you to close CS2 or enable `render_in_game`). Poll state until `variants["<format>:<audio>"].file` exists. |
| `POST /api/clip/{id}/highlight` | `{enabled: true\|false}`. Toggles tight per-kill highlight cut; clears cached variants so next preview re-renders. Returns `highlight_cut`, `highlight_duration`. |
| `POST /api/clip/{id}/caption` | `{caption}` (max 2200 chars). |
| `POST /api/clip/{id}/ai_title` | `{current?, context?}`. Uses configured AI endpoint or built-in generator (in the current app language); returns `{caption, source: "api"\|"local"}`. |
| `POST /api/clip/{id}/studio` | `{caption, audio, format, platform?: "tiktok"\|"instagram"}` (default `tiktok`). Renders if needed, copies caption to clipboard, opens TikTok Studio or Instagram in the browser and reveals the MP4 in Explorer. Returns `opened` or `queued` (+ `platform`). |
| `POST /api/clip/{id}/upload` | `{platform: "tiktok"\|"instagram"\|"youtube", caption, audio, format}`. Queues upload; poll `clips[].post_results[platform].status` (`uploading`, `posted`, `failed`, `not_configured`). |
| `POST /api/clip/{id}/delete` | `{}`. Permanently deletes clip + rendered files. Confirm with user first. |
| `GET /media/<relative media path>` | Streaming audio/video/thumbnails. |
| `POST /api/show_window`, `POST /api/quit` | Show window / shut down app gracefully. |

### Typical agent workflow

```powershell
$base = "http://127.0.0.1:8765"
$state = Invoke-RestMethod "$base/api/state"
$clip  = $state.clips[0]                         # choose with the user
$id    = $clip.id

# 1) Render vertical mix (CS2 must not be running)
Invoke-RestMethod -Method Post "$base/api/clip/$id/preview" `
  -ContentType "application/json" `
  -Body (@{format="vertical"; audio="mix"} | ConvertTo-Json)

# 2) Poll until variants["vertical:mix"].file exists
do { Start-Sleep 1; $c = (Invoke-RestMethod "$base/api/state").clips | Where-Object id -eq $id }
while (-not $c.variants.'vertical:mix')

# 3) Optional: toggle tight highlights, caption, or generate a title
Invoke-RestMethod -Method Post "$base/api/clip/$id/highlight" -ContentType "application/json" -Body '{"enabled":true}'
Invoke-RestMethod -Method Post "$base/api/clip/$id/ai_title" -ContentType "application/json" -Body '{"current":"","context":""}'
Invoke-RestMethod -Method Post "$base/api/clip/$id/caption" -ContentType "application/json" -Body (@{caption="..."} | ConvertTo-Json)

# 4) Publish (only with explicit user consent)
Invoke-RestMethod -Method Post "$base/api/clip/$id/studio" -ContentType "application/json" `
  -Body (@{caption="..."; audio="mix"; format="vertical"} | ConvertTo-Json)
```

### Credentials configuration guidance

**AI titles** — Ask the user for an OpenAI-compatible base URL (e.g. `https://api.openai.com/v1`), model and API key, then `POST /api/integrations/ai` with `{api_base, model, api_key}`. If they have no endpoint, leave everything blank; RoundReel's built-in title generator works offline/en local. Never echo the key back.

**TikTok** — For most users recommend **Open TikTok Studio (PC)** (`POST /studio`), which needs **no API credentials**. For direct API posting:
1. User creates an app at https://developers.tiktok.com with **Login Kit** + **Content Posting API**, adds a Redirect URI (e.g. `https://localhost/callback`) and scopes `user.info.basic`, `video.upload`, `video.publish`.
2. Call `POST /api/auth/tiktok/start` with `client_key`, `client_secret`, `redirect_uri`, and `mode` (`"inbox"` drafts works without audit; `"direct"` requires an audited app).
3. Tell the user to log in in the browser window, then paste the full URL from the address bar after redirect into the UI or to you; send it as `{redirect: "<url>"}` to `POST /api/auth/tiktok/complete`.
4. Poll `GET /api/integrations` / state until `platforms.tiktok.configured` is true.

**YouTube Shorts** — Requires a Google Cloud project with YouTube Data API v3 enabled and an OAuth 2.0 Client ID (Web application) with Authorized redirect URI `http://localhost:8765/oauth/youtube/callback` (or the port shown in app). User provides Client ID + Client Secret to `POST /api/auth/youtube/start` with `{client_id, client_secret, redirect_uri, privacy_status}`, logs in via the opened Google consent URL, copies the redirected full URL and sends it to `POST /api/auth/youtube/complete` as `{redirect}`. Then publish with `{"platform":"youtube","format":"vertical",...}`. Each upload costs ~1600 quota units (10k/day default); unverified Google Cloud projects may have uploads restricted by YouTube (e.g. private).

**Instagram** — Requires an Instagram Creator/Business account linked to a Facebook Page and the user's own Meta app. The user gets a user access token from Graph API Explorer with `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`. Send `{app_id, app_secret, token, page_id?}` to `POST /api/auth/instagram`. Without these, Instagram upload cannot work; do not fabricate tokens.

Secrets are stored in `<data>\secrets\tiktok.json` and `instagram.json` (0600 permissions where supported); `config.toml` / `overrides.json` hold non-secret config. Prefer the API over hand-editing secret files; never commit any of them.

### Configuration files (advanced)

Use the API for language, mic, quota, AI and credentials. For options not exposed in the UI (capture filters, encoder, clip durations, audio gains, music file, VAULT API mode), stop the app and edit:

- `%LOCALAPPDATA%\RoundReel\config.toml` (portable: next to the exe; source: project root) — copy `config.example.toml` as a starting point. Default language: `[app] language = "en"`.
- `<data>\overrides.json` — live overrides written by the app/API (`clips.max_total_gb`, `obs.mic_device_id`, `app.language`, `ai.*`, etc.). Takes precedence over `config.toml`.
- Key OBS setting is auto-managed; do not overwrite the user's own OBS profiles/scenes.

### Local MCP server (Streamable HTTP)

RoundReel also exposes a **stateless MCP server** directly from the existing local dashboard server at `http://127.0.0.1:8765/mcp` (POST JSON-RPC 2.0, `protocolVersion` 2024-11-05 / 2025-03-26 / 2025-06-18). It starts **no extra process or thread**, is lazy-imported on the first MCP request and does nothing while idle, so it costs zero resources during CS2 gameplay. Heavy tools (`render_clip`, `publish_clip`, `open_tiktok_studio`) return an error while `cs2.exe` is running unless `render_in_game` is enabled in settings.

Tools: `get_status`, `list_clips`, `render_clip`, `toggle_highlight`, `set_caption`, `generate_title`, `publish_clip`, `open_tiktok_studio`, `get_settings`, `update_settings`, `configure_ai`.

```powershell
$base = "http://127.0.0.1:8765/mcp"
$init = @{jsonrpc="2.0"; id=1; method="initialize"; params=@{protocolVersion="2024-11-05"; capabilities=@{}; clientInfo=@{name="agent"; version="1"}}} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post $base -ContentType "application/json" -Body $init
$list = @{jsonrpc="2.0"; id=2; method="tools/list"; params=@{}} | ConvertTo-Json
Invoke-RestMethod -Method Post $base -ContentType "application/json" -Body $list
$call = @{jsonrpc="2.0"; id=3; method="tools/call"; params=@{name="list_clips"; arguments=@{limit=5}}} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post $base -ContentType "application/json" -Body $call
```

MCP clients that support remote Streamable HTTP servers can point directly to `http://127.0.0.1:8765/mcp` (no auth, localhost only). Notifications (no `id`) get HTTP 202; `GET /mcp` returns 405 (no SSE stream). `configure_ai` keys are write-only and never returned; ask the user before publishing/deleting anything.

## Source dev commands (only if working from a checkout)

```powershell
python -m clipper doctor                    # diagnostics
python -m clipper app                       # run with console logs
python -m unittest discover -s tests        # 52+ unit tests
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1   # dist\RoundReel.exe
python -m clipper auth tiktok|instagram ... # CLI alternatives for credentials
```

## Known limits / gotchas

- Rendering is **blocked while CS2 is running** by default (to protect FPS); error tells the user to close CS2 or enable `clips.render_in_game` (`render_in_game` in `/api/settings` or MCP `update_settings`). When enabled, `_cancel_auto_render` no longer aborts renders on CS2 start.
- Recording categories: official modes (`capture.clip_modes`, default competitive/premier/faceit/scrimcomp2v2 = Wingman 2v2) on real `de_`/`cs_` maps are always recorded. `capture.record_extra` enables workshop/custom maps and arcade modes (Deathmatch, Casual, Arms Race, Gun Game, etc.); `capture.record_community` enables community/custom modes (mode not in the official list, e.g. `custom`, retakes). Both default `false` and apply live to incoming GSI payloads.
- CS2 detection: if the Steam library isn't auto-discovered set `[capture] cs2_dir` in `config.toml` to the `game/csgo` folder (or its parent). The GSI config is also retried when `cs2.exe` is seen running.
- GSI config self-heal & isolation: the engine checks `gsi_cfg_current(cfg, csgo)` every 10 s (cached CS2 cfg path, ~0.12 ms per check) and immediately when `cs2.exe` starts, and repairs missing/stale `gamestate_integration_roundreel.cfg`. The CS2 process snapshot (`is_process_running`) is polled once per second instead of 4x/s to keep gaming overhead negligible. An explicit `capture.cs2_dir` is authoritative: `find_cs2_csgo_dir` never falls back to another Steam install when it is set, and isolated profiles with `ROUNDREEL_HOME` only touch CS2 when `cs2_dir` is explicitly set (prevents temp/test or portable profiles from overwriting the real CS2 config). After any GSI repair while CS2 is open, CS2 must be restarted to reload the cfg file.
- GSI watchdog failsafe: if `cs2.exe` is running and no GSI payload arrives for 12 s, `engine.gsi_watchdog` is set (shown as a red banner + error pill in the UI and a Windows tray notification via `alert_cb`/`desktop.notify`) telling the user matches will NOT be recorded and to restart CS2. It clears automatically when game data arrives or CS2 closes.
- Black clips / OBS crashes during capture: switch `capture_mode` (`POST /api/settings` or Settings → Video capture) to `"window"` or `"display"`. Black recordings are detected automatically and `capture_mode` falls back to `"display"` for the next session.
- Clip resolution: `clips.resolution` is `"1080p"` (default), `"720p"` or `"480p"`; `media.output_dims` maps it to vertical 1080x1920/720x1280/480x854 and horizontal 1920x1080/1280x720/854x480. Existing variants with old dimensions re-render automatically on next preview/upload.
- Live clips: while a session is recording, the engine enqueues a lightweight `live_clips` worker job about once per second (no encoding). The worker adds clip cards for completed rounds (round_end + post-roll written) with a single-frame thumbnail from the growing MKV; non-round modes wait merge_gap so time grouping is stable. Final `process_session` is idempotent and never duplicates or resurrects clips deleted live. Rendering a live clip still follows `render_in_game` (off by default blocks play/upload; thumbnails/cards still appear).
- Microphone mix: when `duck_game` is true, `media.audio_graph` uses `asplit` so the mic signal goes to both `sidechaincompress` and `amix`; reusing one ffmpeg label silently dropped the mic from mixed clips.
- `engine.capture_notice` in `/api/state` may contain a one-time user-facing warning (e.g. black video fallback).
- A clip needs its original recording file in `Videos\RoundReel\sessions` (or configured `media_dir`); retention deletes old recordings.
- TikTok public direct posting fails with `unaudited_client_can_only_post_to_private_accounts` until the app passes TikTok audit; use inbox mode or TikTok Studio PC.
- YouTube Shorts: use vertical 9:16 clips; uploads cost ~1600 of the default 10,000 daily YouTube Data API quota units (~6/day); unverified Google Cloud projects may be forced private by YouTube until audited/verified.
- Instagram Graph API requires professional IG + linked Facebook Page + Meta app token; long-lived token refreshes while used.
- Managed portable OBS: fetched from `https://api.github.com/repos/obsproject/obs-studio/releases/latest` (first `OBS-Studio-*-Windows-x64.zip` asset; pinned fallback 33.1.0), extracted preserving `<obs>\config`, marker `portable_mode.txt`, launch args include `--portable --disable-updater`. `obs_config.set_obs_config_dir()` is process-global; reset to `None` in tests/legacy mode. Engine kills managed OBS after sessions/app shutdown by matching the full executable path (`obs_manager.managed_obs_pids`), never the user's OBS.
- Legacy OBS mode (`[obs] managed = false`): OBS must be closed when RoundReel writes its profile/scene/WebSocket config; if OBS is open on first launch, ask the user to close it and restart RoundReel.
- The local API is unauthenticated and localhost-only; do not expose port 8765/32123 to the network.
- The app is a desktop GUI; there is no MCP server or cloud API. A remote web chatbot without shell/browser access cannot configure it.
