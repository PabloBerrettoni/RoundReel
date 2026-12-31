/* RoundReel — app UI logic (vanilla JS, no dependencies) */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);

  let I18N = {};
  let LANG = "en";

  const MAP_NAMES = {
    de_mirage: "Mirage", de_inferno: "Inferno", de_dust2: "Dust 2", de_nuke: "Nuke",
    de_overpass: "Overpass", de_ancient: "Ancient", de_anubis: "Anubis", de_vertigo: "Vertigo",
    de_train: "Train", de_cache: "Cache", de_cbble: "Cobblestone", de_tuscan: "Tuscan",
    cs_office: "Office", cs_italy: "Italy", cs_agency: "Agency", cs_havana: "Havana",
  };
  const KIND_LABEL = { ace: "ACE", multi4: "4K", multi3: "3K", multi2: "2K", kill: "KILL" };
  const MODE_LABEL = {
    competitive: "Competitive", premier: "Premier", faceit: "FACEIT",
    scrimcomp2v2: "Wingman 2v2", wingman: "Wingman 2v2",
    deathmatch: "Deathmatch", teamdeathmatch: "Team Deathmatch", casual: "Casual",
    gungameprogressive: "Gun Game", gungametrbomb: "Demolition", armsrace: "Arms Race",
    training: "Training", survival: "Survival", cooperative: "Co-op", skirmish: "Skirmish",
    custom: "Community", scrimcomp5v5: "Community 5v5",
  };
  const PLATFORM_LABEL = { tiktok: "TikTok", instagram: "Instagram", youtube: "YouTube" };
  const AUDIO_OPTIONS = ["game", "mic", "mix", "mix_music"];
  const PLATFORMS = ["tiktok", "instagram", "youtube"];
  function platformShort(p) { return p === "tiktok" ? "TikTok" : (p === "instagram" ? "IG" : "YT"); }

  const S = {
    state: null,
    clips: [],
    selectedIds: new Set(),
    anchorId: null,
    confirmIds: [],
    overridesAudio: {},
    overridesFormat: {},
    sig: "",
    initialized: false,
    seenResults: {},
    player: null,          // {clipId, waiting, error}
    publishing: null,      // {platform, clipId}
    confirming: false,
    quota: null,           // {max_gb, used_bytes, used_gb}
    integrations: null,
    toastTimer: null,
    pollTimer: null,
    stale: false,
    pollFailures: 0,
    lastCaptureNotice: "",
    lastGsiWarning: "",
    lastObsSetup: "",
  };

  // ------------------------------------------------------------------ //
  // i18n
  // ------------------------------------------------------------------ //
  function t(key, vars) {
    let s = Object.prototype.hasOwnProperty.call(I18N, key) ? I18N[key] : key;
    if (vars) {
      s = s.replace(/\{(\w+)\}/g, (m, k) => (vars[k] !== undefined && vars[k] !== null ? String(vars[k]) : m));
    }
    return s;
  }

  function applyStaticI18n() {
    document.documentElement.lang = LANG === "es" ? "es" : (LANG === "pt" ? "pt-BR" : "en");
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const k = el.getAttribute("data-i18n");
      if (k && I18N[k] != null) el.textContent = t(k);
    });
    document.querySelectorAll("[data-i18n-html]").forEach((el) => {
      const k = el.getAttribute("data-i18n-html");
      if (k && I18N[k] != null) el.innerHTML = t(k);
    });
    document.querySelectorAll("[data-i18n-title]").forEach((el) => {
      const k = el.getAttribute("data-i18n-title");
      if (k && I18N[k] != null) el.title = t(k);
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const k = el.getAttribute("data-i18n-placeholder");
      if (k && I18N[k] != null) el.placeholder = t(k);
    });
    document.querySelectorAll("[data-i18n-aria-label]").forEach((el) => {
      const k = el.getAttribute("data-i18n-aria-label");
      if (k && I18N[k] != null) el.setAttribute("aria-label", t(k));
    });
  }

  async function loadI18n() {
    try {
      const r = await fetch("/api/i18n", { cache: "no-store" });
      const data = await r.json();
      if (data && data.ok && data.messages) {
        I18N = data.messages;
        LANG = data.lang || "en";
      }
    } catch (e) { /* keep English inline fallback */ }
    applyStaticI18n();
  }

  // ------------------------------------------------------------------ //
  // Helpers
  // ------------------------------------------------------------------ //
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }
  function clipById(id) { return S.clips.find((c) => c.id === id) || null; }
  function selectedClips() { return S.clips.filter((c) => S.selectedIds.has(c.id)); }
  function selectedClip() { const s = selectedClips(); return s.length === 1 ? s[0] : null; }
  function currentAudio(c) { return S.overridesAudio[c.id] ?? c.audio ?? "mix"; }
  function currentFormat(c) { return S.overridesFormat[c.id] ?? c.format ?? "vertical"; }
  function variantFile(c, fmt, audio) {
    const v = (c.variants || {})[`${fmt}:${audio}`];
    return v && v.file ? v.file : null;
  }
  function mapName(name) {
    if (!name) return "CS2";
    const key = String(name).toLowerCase();
    if (MAP_NAMES[key]) return MAP_NAMES[key];
    let tail = key.split("/").pop();
    for (const p of ["de_", "cs_", "ar_"]) if (tail.startsWith(p)) tail = tail.slice(p.length);
    return tail.replace(/_/g, " ").replace(/\b\w/g, (m) => m.toUpperCase()) || "CS2";
  }
  function fmtDur(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(sec / 60), s = sec % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }
  function displayDur(c) {
    return (c && c.highlight_cut && c.highlight_duration != null) ? c.highlight_duration : (c ? c.duration : 0);
  }
  function modeLabel(m) { return MODE_LABEL[String(m || "").toLowerCase()] || (m ? String(m) : t("meta.match")); }
  function fmtLabel(fmt) { return fmt === "horizontal" ? t("format.short_horizontal") : t("format.short_vertical"); }
  function killsText(n) { return t(n === 1 ? "meta.kill_one" : "meta.kill_many", { n }); }
  function audioText(c) {
    const a = currentAudio(c);
    if (a === "game") return t("audio.text_game");
    if (a === "mic") return t("audio.text_mic");
    if (a === "mix_music") return t("audio.text_mix_music");
    return t("audio.text_mix");
  }

  async function api(path, { method = "GET", body = null } = {}) {
    const opts = { method, headers: {} };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const r = await fetch(path, opts);
    let data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!data || data.ok === false) {
      const msg = (data && data.error) || `Error ${r.status}`;
      const err = new Error(msg);
      err.data = data;
      throw err;
    }
    return data;
  }

  function toast(msg, ms = 3400) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    el.style.animation = "none";
    void el.offsetWidth;
    el.style.animation = "";
    clearTimeout(S.toastTimer);
    S.toastTimer = setTimeout(() => el.classList.add("hidden"), ms);
  }

  // ------------------------------------------------------------------ //
  // State polling
  // ------------------------------------------------------------------ //
  async function loadState(forcePlatforms = false) {
    try {
      const url = "/api/state" + (forcePlatforms ? "?force_platforms=1" : "");
      const st = await fetch(url, { cache: "no-store" }).then((r) => r.json());
      if (!st || st.ok === false) throw new Error(t("status.invalid_state"));
      S.pollFailures = 0;
      applyState(st);
    } catch (e) {
      S.pollFailures++;
      if (S.pollFailures >= 3) {
        setStatus("err", t("status.offline"));
      }
    }
  }

  function applyState(st) {
    S.state = st;
    S.clips = st.clips || [];
    const existingIds = new Set(S.clips.map((c) => c.id));
    for (const id of [...S.selectedIds]) if (!existingIds.has(id)) S.selectedIds.delete(id);
    if (S.anchorId && !existingIds.has(S.anchorId)) S.anchorId = null;
    updateStatus(st);
    updateConns(st);
    if (st.quota) { S.quota = st.quota; updateQuotaUI(); }
    updateGridIfNeeded();
    updateSelectionUI();
    updatePublishingState(st);
    detectResultToasts(st);
    updatePlayerFromState();
    const capNotice = (st.engine && st.engine.capture_notice) || "";
    if (capNotice && capNotice !== S.lastCaptureNotice) {
      S.lastCaptureNotice = capNotice;
      toast(capNotice, 9000);
    }
    const gsiWarn = (st.engine && st.engine.gsi_watchdog) || "";
    const banner = $("#gsiBanner");
    if (banner) {
      banner.classList.toggle("hidden", !gsiWarn);
      if (gsiWarn) banner.textContent = "⚠ " + gsiWarn;
    }
    if (gsiWarn && gsiWarn !== S.lastGsiWarning) {
      S.lastGsiWarning = gsiWarn;
      toast(gsiWarn, 14000);
    } else if (!gsiWarn) {
      S.lastGsiWarning = "";
    }
    const obsSetup = st.engine && st.engine.obs_setup;
    const obsBanner = $("#obsSetupBanner");
    if (obsBanner) {
      const showObs = !!(obsSetup && obsSetup.message && obsSetup.state !== "ready");
      obsBanner.classList.toggle("hidden", !showObs);
      obsBanner.classList.toggle("error", !!(obsSetup && obsSetup.state === "error"));
      if (showObs) obsBanner.textContent = obsSetup.message;
    }
    if (obsSetup && obsSetup.message) {
      const key = `${obsSetup.state}|${obsSetup.message}`;
      if (key !== S.lastObsSetup) {
        S.lastObsSetup = key;
        if (["ready", "fallback", "error"].includes(obsSetup.state)) {
          toast(obsSetup.message, obsSetup.state === "error" ? 12000 : 6000);
        }
      }
    }
    S.initialized = true;
  }

  // ------------------------------------------------------------------ //
  // Status pill + platform chips
  // ------------------------------------------------------------------ //
  function setStatus(kind, text, title) {
    const dot = $("#statusDot");
    dot.className = "dot " + kind;
    $("#statusText").textContent = text;
    $("#status").title = title || text;
  }

  function updateStatus(st) {
    const e = st.engine || {};
    const live = e.live || {};
    const worker = st.worker || {};
    const pending = Number(worker.pending || 0);
    const s = e.session;
    const map = mapName(live.map || (s && s.map));

    if (e.obs_state && ["launching", "connecting", "starting"].includes(e.obs_state) && s) {
      return setStatus("busy", t("status.preparing_session", { map: mapName(s.map) }));
    }
    if (e.recording_active) {
      const round = live.round != null ? t("status.round", { round: live.round }) : "";
      return setStatus("rec", t("status.recording", {
        map, ct: live.score_ct ?? 0, t: live.score_t ?? 0, round, kills: live.kills ?? 0,
      }));
    }
    const obsSetup = e.obs_setup;
    if (obsSetup && obsSetup.active && obsSetup.message) {
      return setStatus("busy", obsSetup.message, obsSetup.message);
    }
    if (e.obs_error) return setStatus("err", `OBS: ${e.obs_error}`, e.obs_error);
    if (e.gsi_error) return setStatus("err", `GSI: ${e.gsi_error}`, e.gsi_error);
    if (e.gsi_watchdog) return setStatus("err", t("status.gsi_no_data"), e.gsi_watchdog);
    if (s) return setStatus("busy", t("status.match_preparing", { map: mapName(s.map) }));
    if (pending > 0) return setStatus("busy", t("status.creating_clips", { n: pending }));
    if (!e.cs2_running) return setStatus("idle", t("status.idle"));
    if (live.in_match && !live.clippable) {
      return setStatus("warn", t("status.not_recorded", { mode: modeLabel(live.mode), map: mapName(live.map) }));
    }
    const age = e.last_gsi_age;
    if (live.in_match && live.clippable) {
      const phase = live.phase === "warmup" ? t("status.warmup") : `${live.score_ct ?? 0}-${live.score_t ?? 0}`;
      return setStatus("ok", t("status.match_detected", { map: mapName(live.map), phase }));
    }
    if (age == null || age > 20) return setStatus("warn", t("status.cs2_no_data"));
    return setStatus("ok", t("status.cs2_open"));
  }

  function updateConns(st) {
    const wrap = $("#conns");
    const plats = st.platforms || {};
    const parts = [];
    for (const p of PLATFORMS) {
      const info = plats[p] || {};
      const on = !!info.configured;
      const label = platformShort(p);
      const title = info.detail || (on ? t("conns.connected") : t("conns.disconnected"));
      parts.push(`<span class="chip ${on ? "on" : "off"}" data-creds="1" title="${esc(title)}">${label}</span>`);
    }
    wrap.innerHTML = parts.join("");
  }

  // ------------------------------------------------------------------ //
  // Grid
  // ------------------------------------------------------------------ //
  function gridSignature() {
    return JSON.stringify(S.clips.map((c) => [
      c.id, c.status, c.render_state, c.thumb, c.caption, currentAudio(c), currentFormat(c),
      c.highlight_cut, c.highlight_duration,
      Object.keys(c.variants || {}).sort(), c.post_results || {},
    ]));
  }

  function updateGridIfNeeded() {
    const sig = gridSignature();
    if (sig === S.sig) return;
    S.sig = sig;
    renderGrid();
  }

  function platformMarks(c) {
    const out = [];
    for (const p of PLATFORMS) {
      const r = (c.post_results || {})[p];
      if (!r) continue;
      const label = platformShort(p);
      let cls = "st-pending", txt = label;
      if (r.status === "posted") {
        if (r.mode === "inbox") { txt = "📥 TikTok"; cls = "st-ok"; }
        else { txt = "✓ " + label; cls = "st-ok"; }
      } else if (r.status === "uploading") { txt = "⏳ " + label; cls = "st-busy"; }
      else if (r.status === "failed") { txt = "✕ " + label; cls = "st-fail"; }
      else if (r.status === "not_configured") { txt = "⚠ " + label; cls = "st-warn"; }
      else { txt = "… " + label; cls = "st-busy"; }
      out.push(`<span class="pmark ${cls}" title="${esc(r.error || r.url || label)}">${esc(txt)}</span>`);
    }
    return out.join("");
  }

  function renderGrid() {
    const grid = $("#grid");
    const scroll = grid.scrollTop;
    const empty = S.clips.length === 0;
    $("#empty").classList.toggle("hidden", !empty);
    if (empty) { grid.innerHTML = ""; return; }
    grid.innerHTML = S.clips.map((c) => {
      const thumb = c.thumb
        ? `<img src="/media/${esc(c.thumb)}?v=${Math.round(c.created_at || 0)}" alt="" draggable="false">`
        : `<div class="no-thumb">🎯</div>`;
      const sel = S.selectedIds.has(c.id) ? " selected" : "";
      const kindCls = c.kind === "ace" ? " ace" : (c.kind === "multi4" ? " multi4" : "");
      const pend = c.render_state === "rendering"
        ? `<span class="pmark st-busy">⏳ render</span>` : "";
      const err = c.render_state === "error"
        ? `<span class="pmark st-fail" title="${esc(c.render_error || "")}">⚠ error</span>` : "";
      const subBits = [];
      if (c.kills_count > 1) subBits.push(`${c.kills_count}K`);
      if (c.weapon) subBits.push(c.weapon);
      if (c.headshots > 0) subBits.push(t("meta.hs", { n: c.headshots }));
      const firstLine = String(c.caption || "").split("\n")[0];
      return `<div class="card${sel}" data-id="${esc(c.id)}" tabindex="0" title="${esc(firstLine)}">
        <div class="thumb">${thumb}</div>
        <span class="badge-kind${kindCls}">${esc(KIND_LABEL[c.kind] || c.title || "CLIP")}</span>
        <div class="marks">${pend}${err}${platformMarks(c)}</div>
        <span class="play-fab" aria-hidden="true">▶</span>
        <div class="card-meta">
          <div class="meta-left">
            <span class="meta-map">${esc(mapName(c.map))}</span>
            <span class="meta-sub">${esc(subBits.join(" · "))}</span>
          </div>
          <span class="dur">${fmtDur(displayDur(c))}${c.highlight_cut ? " ✂️" : ""}</span>
        </div>
      </div>`;
    }).join("");
    grid.scrollTop = scroll;
  }

  function syncCardSelection() {
    for (const card of document.querySelectorAll("#grid .card")) {
      card.classList.toggle("selected", S.selectedIds.has(card.dataset.id));
    }
  }

  function selectClip(id, { toggle = false, range = false } = {}) {
    const ids = S.clips.map((c) => c.id);
    if (!ids.includes(id)) return;
    if (range && S.anchorId && ids.includes(S.anchorId)) {
      const a = ids.indexOf(S.anchorId), b = ids.indexOf(id);
      const lo = Math.min(a, b), hi = Math.max(a, b);
      S.selectedIds.clear();
      for (let i = lo; i <= hi; i++) S.selectedIds.add(ids[i]);
    } else if (toggle) {
      if (S.selectedIds.has(id)) S.selectedIds.delete(id);
      else S.selectedIds.add(id);
      S.anchorId = id;
    } else {
      S.selectedIds.clear();
      S.selectedIds.add(id);
      S.anchorId = id;
    }
    syncCardSelection();
    updateSelectionUI();
  }

  function updateSelectionUI() {
    const clips = selectedClips();
    const n = clips.length;
    const c = n === 1 ? clips[0] : null;
    const single = n === 1;
    const has = n > 0;
    if (single) {
      $("#selTitle").textContent = t("selection.title_sel", {
        kind: KIND_LABEL[c.kind] || c.title, map: mapName(c.map),
      });
      const bits = [];
      bits.push(killsText(c.kills_count || 0));
      if (c.headshots > 0) bits.push(t("meta.hs", { n: c.headshots }));
      bits.push(c.weapon || t("meta.weapon"));
      bits.push(modeLabel(c.mode));
      bits.push(audioText(c));
      bits.push(fmtLabel(currentFormat(c)));
      $("#selMeta").textContent = bits.join(" ? ");
      $("#selEyebrow").textContent = c.auto_selected ? t("selection.eyebrow_auto") : t("selection.eyebrow");
    } else if (n > 1) {
      $("#selTitle").textContent = t("selection.title_multi", { n });
      $("#selMeta").textContent = t("selection.meta_multi");
      $("#selEyebrow").textContent = t("selection.eyebrow_multi", { n });
    } else {
      $("#selTitle").textContent = t("selection.title");
      $("#selMeta").textContent = t("selection.meta_hint");
      $("#selEyebrow").textContent = t("selection.eyebrow");
    }
    const selAudio = $("#optAudio"), selFormat = $("#optFormat");
    selAudio.disabled = !single;
    selFormat.disabled = !single;
    if (single) {
      selAudio.value = currentAudio(c);
      selFormat.value = currentFormat(c);
    }
    $("#btnPlay").disabled = !single;
    const hlBtn = $("#btnHighlights");
    if (hlBtn) {
      hlBtn.disabled = !single;
      hlBtn.classList.toggle("on", !!(single && c.highlight_cut));
      hlBtn.textContent = (single && c.highlight_cut) ? t("actions.highlights_on") : t("actions.highlights_btn");
    }
    $("#btnTiktok").disabled = !single;
    $("#btnInstagram").disabled = !single;
    $("#btnYoutube").disabled = !single;
    const delBtn = $("#btnDelete");
    delBtn.disabled = !has;
    const delLabel = delBtn.querySelector("span");
    if (delLabel) delLabel.textContent = n > 1 ? t("actions.delete_many", { n }) : t("actions.delete");
    // music option availability
    const musicAvail = !!(S.state && S.state.defaults && S.state.defaults.music_available);
    const opt = selAudio.querySelector('option[value="mix_music"]');
    if (opt) {
      opt.disabled = !musicAvail;
      opt.textContent = musicAvail ? t("audio.mix_music") : t("audio.mix_music_nomusic");
    }
    if (single && !musicAvail && currentAudio(c) === "mix_music") {
      S.overridesAudio[c.id] = "mix";
      selAudio.value = "mix";
    }
  }

  // ------------------------------------------------------------------ //
  // Player
  // ------------------------------------------------------------------ //
  function playerKey(c) { return `${currentFormat(c)}:${currentAudio(c)}`; }

  function setLoader(text, { spinner = true, retry = false } = {}) {
    $("#playerLoader").classList.remove("hidden");
    $("#playerLoaderText").textContent = text;
    $("#playerSpinner").classList.toggle("hidden", !spinner);
    $("#playerRetry").classList.toggle("hidden", !retry);
  }

  async function openPlayer(clipId, retry = false) {
    const c = clipById(clipId);
    if (!c) return;
    const video = $("#playerVideo");
    video.pause();
    video.removeAttribute("src");
    video.load();
    S.player = { clipId, waiting: true, error: null };
    const title = t("selection.title_sel", { kind: KIND_LABEL[c.kind] || c.title, map: mapName(c.map) });
    $("#playerTitle").textContent = `${title} · ${c.weapon || ""}`;
    const metaBits = [
      killsText(c.kills_count || 0),
      ...(c.headshots ? [t("meta.hs", { n: c.headshots })] : []),
      fmtDur(displayDur(c)),
      ...(c.highlight_cut ? [t("meta.highlights_mode")] : []),
      audioText(c),
      fmtLabel(currentFormat(c)),
    ];
    $("#playerMeta").textContent = metaBits.join(" · ");
    $("#playerOverlay").classList.remove("hidden");
    setLoader(t("player.preparing"));
    try {
      const res = await api(`/api/clip/${encodeURIComponent(clipId)}/preview`, {
        method: "POST",
        body: { format: currentFormat(c), audio: currentAudio(c), retry: !!retry },
      });
      if (!S.player || S.player.clipId !== clipId) return;
      if (res.ready && res.url) {
        const v = (c.variants || {})[`${currentFormat(c)}:${currentAudio(c)}`];
        const bust = (v && v.rendered_at) ? encodeURIComponent(v.rendered_at) : Date.now();
        return playUrl(res.url + (res.url.includes("?") ? "&" : "?") + "v=" + bust);
      }
      if (res.error) return playerError(res.error);
      setLoader(t("player.rendering"));
    } catch (e) {
      playerError(e.message || t("player.open_failed"));
    }
  }

  function playUrl(url) {
    const video = $("#playerVideo");
    S.player = { ...(S.player || {}), waiting: false, error: null };
    $("#playerLoader").classList.add("hidden");
    if (video.getAttribute("src") !== url) {
      video.src = url;
      video.load();
    }
    video.play().catch(() => {});
  }

  function playerError(msg) {
    if (S.player) S.player.error = msg;
    setLoader(msg, { spinner: false, retry: true });
  }

  function updatePlayerFromState() {
    if (!S.player) return;
    const c = clipById(S.player.clipId);
    if (!c) { closePlayer(); return; }
    if (S.player.waiting) {
      const varKey = `${currentFormat(c)}:${currentAudio(c)}`;
      const v = (c.variants || {})[varKey];
      if (v && v.file) {
        // Unique URL per render: WebView2 can otherwise keep serving the previous file
        // from its media cache when the same variant was re-rendered (e.g. highlights on/off).
        return playUrl("/media/" + v.file + "?v=" + encodeURIComponent(v.rendered_at || Date.now()));
      }
      if (c.render_state === "error") return playerError(c.render_error || t("player.render_failed"));
    }
  }

  function closePlayer() {
    const video = $("#playerVideo");
    try { video.pause(); video.removeAttribute("src"); video.load(); } catch (e) {}
    S.player = null;
    $("#playerOverlay").classList.add("hidden");
  }

  async function toggleHighlights() {
    const c = selectedClip();
    if (!c) return;
    const btn = $("#btnHighlights");
    if (!btn || btn.disabled) return;
    const enable = !c.highlight_cut;
    const oldDur = c.duration;
    const oldLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = enable ? t("actions.player_trimming") : t("actions.player_updating");
    try {
      const res = await api(`/api/clip/${encodeURIComponent(c.id)}/highlight`, {
        method: "POST", body: { enabled: enable },
      });
      const idx = S.clips.findIndex((x) => x.id === c.id);
      if (idx >= 0) {
        S.clips[idx] = {
          ...S.clips[idx],
          highlight_cut: !!res.highlight_cut,
          highlight_duration: res.highlight_duration,
          variants: {},
          render_state: null,
          render_error: null,
        };
      }
      S.sig = "";
      updateSelectionUI();
      if (enable && res.highlight_duration) {
        toast(t("toast.hl_on", { old: fmtDur(oldDur), new: fmtDur(res.highlight_duration) }), 4800);
      } else if (!enable) {
        toast(t("toast.hl_off"), 3600);
      }
      loadState();
    } catch (e) {
      btn.disabled = false;
      btn.textContent = oldLabel;
      toast(t("toast.hl_failed", { error: e.message }), 4600);
    }
  }

  // ------------------------------------------------------------------ //
  // Publish modal
  // ------------------------------------------------------------------ //
  function platformInfo(platform) {
    return ((S.state && S.state.platforms) || {})[platform] || {};
  }

  function refreshPublishWarn() {
    if (!S.publishing) return;
    const { platform } = S.publishing;
    const info = platformInfo(platform);
    const warn = $("#pubWarn");
    const submit = $("#pubSubmit");
    if (info.configured) {
      warn.classList.add("hidden");
      submit.disabled = false;
    } else {
      warn.classList.remove("hidden");
      const platformName = PLATFORM_LABEL[platform];
      const detail = info.detail || t("publish.warn_detail_fallback");
      const hint = platform === "tiktok" ? " " + t("publish.warn_tiktok_hint")
        : platform === "youtube" ? " " + t("publish.warn_youtube_hint") : "";
      warn.innerHTML = `<b>${esc(t("publish.warn_title", { platform: platformName }))}</b> ${esc(detail)}<br>${hint} ${t("publish.warn_docs")}`;
      submit.disabled = true;
    }
  }

  function openPublish(platform) {
    const c = selectedClip();
    if (!c) return;
    S.publishing = { platform, clipId: c.id };
    const isTt = platform === "tiktok";
    const isIg = platform === "instagram";
    const hasPc = isTt || isIg;
    const logo = platform === "tiktok" ? "TT" : (platform === "instagram" ? "IG" : "YT");
    $("#pubLogo").textContent = logo;
    $("#pubLogo").classList.toggle("ig", platform === "instagram");
    $("#pubTitle").textContent = t("publish.up_title_" + platform);
    $("#pubSub").textContent = `${KIND_LABEL[c.kind] || c.title} · ${mapName(c.map)} · ${fmtDur(c.duration)} · ${c.weapon || ""}`;
    $("#pubOpts").textContent = `${audioText(c)}  ·  ${fmtLabel(currentFormat(c))}`;
    const ta = $("#pubCaption");
    ta.value = c.caption || "";
    updatePubCount();
    $("#pubAiNote").textContent = "";
    $("#pubAiCtx").value = "";
    $("#pubAi").classList.remove("spin");
    $("#pubAi").disabled = false;
    $("#pubSubmit").textContent = t("publish.submit_" + platform);
    $("#pubSubmit").classList.remove("busy");
    const studioBtn = $("#pubStudio");
    studioBtn.classList.toggle("hidden", !hasPc);
    studioBtn.disabled = false;
    studioBtn.textContent = t(isIg ? "publish.ig_pc_btn" : "publish.studio_btn");
    studioBtn.title = t(isIg ? "publish.ig_pc_title" : "publish.studio_title");
    const pcHint = $("#pubPcHint");
    pcHint.classList.toggle("hidden", !hasPc);
    if (hasPc) pcHint.innerHTML = t(isIg ? "publish.ig_pc_hint_html" : "publish.pc_hint_html");
    refreshPublishWarn();
    $("#publishOverlay").classList.remove("hidden");
    setTimeout(() => { try { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); } catch (e) {} }, 30);
  }

  function closePublish() {
    S.publishing = null;
    $("#publishOverlay").classList.add("hidden");
  }

  function updatePubCount() {
    const ta = $("#pubCaption");
    const el = $("#pubCount");
    if (ta && el) el.textContent = `${ta.value.length} / 2200`;
  }

  function updatePublishingState(st) {
    if (!S.publishing) return;
    // keep the "not connected" warning in sync if platforms connect/disconnect
    const info = ((st.platforms || {})[S.publishing.platform]) || {};
    const warn = $("#pubWarn");
    if (!warn.classList.contains("hidden") && info.configured) refreshPublishWarn();
    if (warn.classList.contains("hidden") && !info.configured) refreshPublishWarn();
  }

  async function aiTitle() {
    if (!S.publishing) return;
    const { clipId } = S.publishing;
    const c = clipById(clipId);
    if (!c) return;
    const btn = $("#pubAi");
    if (btn.classList.contains("spin")) return;
    btn.classList.add("spin");
    btn.disabled = true;
    const ctx = ($("#pubAiCtx").value || "").trim();
    $("#pubAiNote").textContent = ctx ? t("publish.ai_thinking_ctx") : t("publish.ai_thinking");
    try {
      const res = await api(`/api/clip/${encodeURIComponent(clipId)}/ai_title`, {
        method: "POST", body: { current: $("#pubCaption").value, context: ctx },
      });
      if (res.caption) {
        $("#pubCaption").value = res.caption;
        updatePubCount();
        $("#pubAiNote").textContent = res.source === "api" ? t("publish.ai_done_api") : t("publish.ai_done_local");
      }
    } catch (e) {
      $("#pubAiNote").textContent = t("publish.ai_failed_note");
      toast(t("publish.ai_failed", { error: e.message }));
    } finally {
      btn.classList.remove("spin");
      btn.disabled = false;
    }
  }

  async function submitPublish() {
    if (!S.publishing) return;
    const { platform, clipId } = S.publishing;
    const c = clipById(clipId);
    if (!c) return;
    const caption = $("#pubCaption").value.trim();
    if (!caption) { toast(t("publish.need_caption")); return; }
    const submit = $("#pubSubmit");
    if (submit.classList.contains("busy") || submit.disabled) return;
    submit.classList.add("busy");
    const oldLabel = submit.textContent;
    submit.textContent = t("publish.sending");
    try {
      const res = await api(`/api/clip/${encodeURIComponent(clipId)}/upload`, {
        method: "POST",
        body: { platform, caption, audio: currentAudio(c), format: currentFormat(c) },
      });
      delete S.overridesAudio[clipId];
      delete S.overridesFormat[clipId];
      if (res.clip) {
        const idx = S.clips.findIndex((x) => x.id === clipId);
        if (idx >= 0) S.clips[idx] = { ...S.clips[idx], ...res.clip };
      }
      closePublish();
      toast(t("publish.uploading_" + platform));
      S.sig = "";
      loadState();
    } catch (e) {
      toast(t("publish.failed", { error: e.message }), 4200);
      submit.classList.remove("busy");
      submit.textContent = oldLabel;
    }
  }

  async function openPcUpload() {
    if (!S.publishing) return;
    const { platform, clipId } = S.publishing;
    if (platform !== "tiktok" && platform !== "instagram") return;
    const c = clipById(clipId);
    if (!c) return;
    const isIg = platform === "instagram";
    const caption = $("#pubCaption").value.trim();
    if (!caption) { toast(t(isIg ? "publish.ig_pc_need_caption" : "publish.studio_need_caption")); return; }
    const btn = $("#pubStudio");
    if (btn.disabled) return;
    btn.disabled = true;
    const oldLabel = btn.textContent;
    btn.textContent = t("publish.studio_preparing");
    try {
      const res = await api(`/api/clip/${encodeURIComponent(clipId)}/studio`, {
        method: "POST",
        body: { platform, caption, audio: currentAudio(c), format: currentFormat(c) },
      });
      delete S.overridesAudio[clipId];
      delete S.overridesFormat[clipId];
      if (res.clip) {
        const idx = S.clips.findIndex((x) => x.id === clipId);
        if (idx >= 0) S.clips[idx] = { ...S.clips[idx], ...res.clip };
      }
      closePublish();
      if (res.opened) {
        if (res.clipboard === false) {
          toast(t(isIg ? "publish.ig_pc_opened_noclip" : "publish.studio_opened_noclip"), 5600);
        } else {
          toast(t(isIg ? "publish.ig_pc_opened" : "publish.studio_opened"), 5800);
        }
      } else {
        toast(t(isIg ? "publish.ig_pc_rendering" : "publish.studio_rendering"), 4600);
      }
      S.sig = "";
      loadState();
    } catch (e) {
      btn.disabled = false;
      btn.textContent = oldLabel;
      toast(t(isIg ? "publish.ig_pc_failed" : "publish.studio_failed", { error: e.message }), 4800);
    }
  }

  function detectResultToasts(st) {
    for (const c of (st.clips || [])) {
      for (const p of PLATFORMS) {
        const r = (c.post_results || {})[p];
        if (!r) continue;
        const key = c.id + "|" + p;
        const sig = `${r.status}|${r.at || ""}`;
        const prev = S.seenResults[key];
        if (prev === sig) continue;
        S.seenResults[key] = sig;
        if (!S.initialized || prev === undefined) continue;
        const label = PLATFORM_LABEL[p];
        if (r.status === "posted") {
          if (r.mode === "inbox") toast(t("toast.result_inbox", { platform: label }), 5200);
          else toast(t("toast.result_posted", { platform: label }), 4200);
        } else if (r.status === "failed") {
          toast(t("toast.result_failed", { platform: label, error: r.error || "" }), 5600);
        } else if (r.status === "not_configured") {
          toast(t("toast.result_not_configured", { platform: label }), 4200);
        }
      }
    }
  }

  // ------------------------------------------------------------------ //
  // Settings (language, microphone, clip storage limit)
  // ------------------------------------------------------------------ //
  function fmtGB(bytes) {
    const gb = (Number(bytes) || 0) / (1024 ** 3);
    if (gb >= 1) return gb.toFixed(2) + " GB";
    return Math.max(0, gb * 1024).toFixed(1) + " MB";
  }
  function quotaMax() { return S.quota ? (Number(S.quota.max_gb) || 0) : 0; }

  function updateQuotaUI() {
    const el = $("#quotaUsage"), fill = $("#quotaBarFill");
    if (!el || !fill || !S.quota) return;
    const used = Number(S.quota.used_bytes) || 0;
    const max = quotaMax();
    el.textContent = max > 0
      ? t("settings.quota_usage_with_max", { used: fmtGB(used), max })
      : t("settings.quota_usage_no_max", { used: fmtGB(used) });
    fill.classList.remove("off", "warn", "high");
    if (max > 0) {
      const pct = Math.max(0, Math.min(100, (used / (max * 1024 ** 3)) * 100));
      fill.style.width = pct + "%";
      if (pct >= 90) fill.classList.add("high");
      else if (pct >= 70) fill.classList.add("warn");
    } else {
      fill.style.width = "0%";
      fill.classList.add("off");
    }
  }

  async function loadMicDevices() {
    const sel = $("#setMic");
    if (!sel) return;
    const previous = sel.value || "default";
    sel.disabled = true;
    sel.innerHTML = `<option value="default">${esc(t("settings.mic_loading"))}</option>`;
    try {
      const res = await api("/api/mics");
      const devices = Array.isArray(res.devices) ? res.devices : [];
      const cur = res.selected || "default";
      sel.innerHTML = devices.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("");
      if (!devices.some((d) => d.id === cur)) {
        sel.insertAdjacentHTML("beforeend", `<option value="${esc(cur)}">${esc(t("settings.mic_current_unavailable"))}</option>`);
      }
      sel.value = cur;
      if (!sel.value && previous) sel.value = previous;
      sel.disabled = false;
      $("#setMicHint").textContent = res.obs_running ? t("settings.mic_hint_obs") : t("settings.mic_hint");
    } catch (e) {
      sel.innerHTML = `<option value="default">${esc(t("mic.default_name"))}</option>`;
      sel.disabled = false;
      $("#setMicHint").textContent = t("settings.mic_hint_fallback");
    }
  }

  async function openClipsFolder() {
    const btn = $("#setOpenFolder");
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    try {
      await api("/api/open_folder", { method: "POST", body: { folder: "clips" } });
    } catch (e) {
      toast(t("settings.open_folder_failed", { error: e.message }), 4200);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function openSettings() {
    if (S.state && S.state.quota) S.quota = S.state.quota;
    const langSel = $("#setLang");
    if (langSel) langSel.value = (S.state && S.state.language) || LANG || "en";
    const capSel = $("#setCapture");
    if (capSel) capSel.value = (S.state && S.state.capture_mode) || "game";
    const resSel = $("#setResolution");
    if (resSel) resSel.value = (S.state && S.state.resolution) || "1080p";
    const rc = $("#setRecordCommunity");
    if (rc) rc.checked = !!(S.state && S.state.record_community);
    const re = $("#setRecordExtra");
    if (re) re.checked = !!(S.state && S.state.record_extra);
    const rig = $("#setRenderInGame");
    if (rig) rig.checked = !!(S.state && S.state.render_in_game);
    const input = $("#setLimit");
    const max = quotaMax();
    input.value = Number.isInteger(max) ? String(max) : String(Math.round(max * 100) / 100);
    updateQuotaUI();
    $("#settingsOverlay").classList.remove("hidden");
    loadMicDevices();
    setTimeout(() => { try { input.focus(); input.select(); } catch (e) {} }, 30);
  }

  function closeSettings() {
    $("#settingsOverlay").classList.add("hidden");
  }

  async function saveSettings() {
    const raw = String($("#setLimit").value || "").trim().replace(",", ".");
    const v = Number(raw);
    if (!isFinite(v) || v < 0) { toast(t("settings.toast_bad_number")); return; }
    const btn = $("#setSave");
    if (btn.classList.contains("busy")) return;
    const micSel = $("#setMic");
    const micId = (micSel && micSel.value) ? micSel.value : "default";
    const langSel = $("#setLang");
    const lang = (langSel && langSel.value) ? langSel.value : (LANG || "en");
    const capSel = $("#setCapture");
    const captureMode = (capSel && capSel.value) ? capSel.value : "game";
    const resSel = $("#setResolution");
    const resolution = (resSel && resSel.value) ? resSel.value : "1080p";
    const renderInGame = !!($("#setRenderInGame") && $("#setRenderInGame").checked);
    const recordCommunity = !!($("#setRecordCommunity") && $("#setRecordCommunity").checked);
    const recordExtra = !!($("#setRecordExtra") && $("#setRecordExtra").checked);
    btn.classList.add("busy");
    try {
      const res = await api("/api/settings", {
        method: "POST",
        body: {
          max_total_gb: v, mic_device_id: micId, language: lang, capture_mode: captureMode,
          resolution, render_in_game: renderInGame,
          record_community: recordCommunity, record_extra: recordExtra,
        },
      });
      if (res.quota) { S.quota = res.quota; updateQuotaUI(); }
      closeSettings();
      if (res.language_changed) { location.reload(); return; }
      S.sig = "";
      const parts = [];
      if (res.capture_needs_obs_restart) parts.push(t("settings.toast_capture_obs"));
      if (res.mic_needs_obs_restart) parts.push(t("settings.toast_mic_obs"));
      else if (res.mic_applied) parts.push(t("settings.toast_mic_applied", { name: res.mic_name || micId }));
      if (v === 0) parts.push(t("settings.toast_limit_off"));
      else parts.push(t("settings.toast_limit_on", { gb: v }));
      toast(parts.length ? parts.join(" · ") : t("settings.toast_saved"), 4800);
      loadState();
    } catch (e) {
      toast(t("settings.toast_failed", { error: e.message }));
    } finally {
      btn.classList.remove("busy");
    }
  }

  // ------------------------------------------------------------------ //
  // Accounts & AI modal
  // ------------------------------------------------------------------ //
  function setCredBadge(id, text, on, title) {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("on", !!on);
    el.title = title || text;
  }

  async function loadIntegrations() {
    try {
      const res = await api("/api/integrations");
      S.integrations = res;
      const ai = res.ai || {};
      $("#aiBase").value = ai.api_base || "";
      $("#aiModel").value = ai.model || "";
      $("#aiKey").value = "";
      $("#aiKey").placeholder = ai.has_key ? t("creds.saved_placeholder") : t("creds.empty_placeholder");
      const aiOn = !!(ai.api_base && ai.model);
      setCredBadge("#aiCredStatus", aiOn ? t("creds.ai_status_configured") : t("creds.ai_status_local"), aiOn);

      const tt = res.tiktok || {};
      $("#ttKey").value = tt.client_key || "";
      $("#ttSecret").value = "";
      $("#ttSecret").placeholder = tt.has_secret ? t("creds.saved_placeholder") : t("creds.empty_placeholder");
      $("#ttRedirect").value = tt.redirect_uri || t("creds.tt_redirect_default");
      $("#ttMode").value = tt.mode === "inbox" ? "inbox" : "direct";
      const ttInfo = (res.platforms || {}).tiktok || {};
      const ttOn = !!ttInfo.configured;
      setCredBadge("#ttCredStatus", ttOn ? t("creds.status_connected") : t("creds.status_not_connected"),
        ttOn, ttInfo.detail || "");

      const ig = res.instagram || {};
      $("#igAppId").value = ig.app_id || "";
      $("#igAppSecret").value = "";
      $("#igAppSecret").placeholder = ig.has_secret ? t("creds.saved_placeholder") : t("creds.empty_placeholder");
      $("#igToken").value = "";
      $("#igPageId").value = ig.page_id || "";
      const igInfo = (res.platforms || {}).instagram || {};
      const igOn = !!igInfo.configured;
      setCredBadge("#igCredStatus", igOn ? t("creds.status_connected") : t("creds.status_not_connected"),
        igOn, igInfo.detail || "");

      const yt = res.youtube || {};
      $("#ytClientId").value = yt.client_id || "";
      $("#ytClientSecret").value = "";
      $("#ytClientSecret").placeholder = yt.has_secret ? t("creds.saved_placeholder") : t("creds.empty_placeholder");
      $("#ytRedirect").value = yt.redirect_uri || "";
      $("#ytPrivacy").value = ["public", "unlisted", "private"].includes(yt.privacy_status) ? yt.privacy_status : "public";
      const ytInfo = (res.platforms || {}).youtube || {};
      const ytOn = !!ytInfo.configured;
      setCredBadge("#ytCredStatus", ytOn ? t("creds.status_connected") : t("creds.status_not_connected"),
        ytOn, ytInfo.detail || "");
    } catch (e) {
      toast(t("settings.toast_failed", { error: e.message }));
    }
  }

  function openCreds() {
    $("#credsOverlay").classList.remove("hidden");
    $("#ttFlow").classList.add("hidden");
    $("#ttAuthUrl").value = "";
    $("#ttRedirectPasted").value = "";
    $("#ytFlow").classList.add("hidden");
    $("#ytAuthUrl").value = "";
    $("#ytRedirectPasted").value = "";
    loadIntegrations();
  }

  function closeCreds() {
    $("#credsOverlay").classList.add("hidden");
  }

  async function saveAiSettings() {
    const btn = $("#aiSave");
    if (btn.classList.contains("busy")) return;
    btn.classList.add("busy");
    try {
      const res = await api("/api/integrations/ai", {
        method: "POST",
        body: {
          api_base: ($("#aiBase").value || "").trim(),
          model: ($("#aiModel").value || "").trim(),
          api_key: ($("#aiKey").value || "").trim(),
        },
      });
      toast(res.message || t("creds.ai_saved"));
      await loadIntegrations();
    } catch (e) {
      toast(t("creds.ai_failed", { error: e.message }), 4800);
    } finally {
      btn.classList.remove("busy");
    }
  }

  async function startTikTokAuth() {
    const btn = $("#ttStart");
    if (btn.classList.contains("busy")) return;
    const oldLabel = btn.textContent;
    btn.classList.add("busy");
    btn.textContent = t("creds.tt_starting");
    try {
      const res = await api("/api/auth/tiktok/start", {
        method: "POST",
        body: {
          client_key: ($("#ttKey").value || "").trim(),
          client_secret: ($("#ttSecret").value || "").trim(),
          redirect_uri: ($("#ttRedirect").value || "").trim(),
          mode: $("#ttMode").value || "direct",
        },
      });
      $("#ttAuthUrl").value = res.auth_url || "";
      $("#ttRedirectPasted").value = "";
      $("#ttFlow").classList.remove("hidden");
      await loadIntegrations();
    } catch (e) {
      toast(t("creds.tt_failed", { error: e.message }), 5600);
    } finally {
      btn.classList.remove("busy");
      btn.textContent = oldLabel;
    }
  }

  async function copyTikTokUrl() {
    const url = $("#ttAuthUrl").value || "";
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      toast(t("creds.tt_link_copied"));
    } catch (e) {
      const input = $("#ttAuthUrl");
      try { input.select(); document.execCommand("copy"); toast(t("creds.tt_link_copied")); } catch (err) {}
    }
  }

  async function finishTikTokAuth() {
    const pasted = ($("#ttRedirectPasted").value || "").trim();
    if (!pasted) { toast(t("creds.tt_need_redirect")); return; }
    const btn = $("#ttFinish");
    if (btn.classList.contains("busy")) return;
    const oldLabel = btn.textContent;
    btn.classList.add("busy");
    btn.textContent = t("creds.tt_finishing");
    try {
      const res = await api("/api/auth/tiktok/complete", { method: "POST", body: { redirect: pasted } });
      $("#ttFlow").classList.add("hidden");
      $("#ttRedirectPasted").value = "";
      toast(res.message || t("creds.tt_connected"), 4600);
      await loadIntegrations();
      loadState();
    } catch (e) {
      toast(t("creds.tt_failed", { error: e.message }), 5600);
    } finally {
      btn.classList.remove("busy");
      btn.textContent = oldLabel;
    }
  }

  async function startYouTubeAuth() {
    const btn = $("#ytStart");
    if (btn.classList.contains("busy")) return;
    const oldLabel = btn.textContent;
    btn.classList.add("busy");
    btn.textContent = t("creds.yt_starting");
    try {
      const res = await api("/api/auth/youtube/start", {
        method: "POST",
        body: {
          client_id: ($("#ytClientId").value || "").trim(),
          client_secret: ($("#ytClientSecret").value || "").trim(),
          redirect_uri: ($("#ytRedirect").value || "").trim(),
          privacy_status: $("#ytPrivacy").value || "public",
        },
      });
      $("#ytAuthUrl").value = res.auth_url || "";
      $("#ytRedirectPasted").value = "";
      $("#ytFlow").classList.remove("hidden");
      await loadIntegrations();
    } catch (e) {
      toast(t("creds.yt_failed", { error: e.message }), 5600);
    } finally {
      btn.classList.remove("busy");
      btn.textContent = oldLabel;
    }
  }

  async function copyYouTubeUrl() {
    const url = $("#ytAuthUrl").value || "";
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      toast(t("creds.tt_link_copied"));
    } catch (e) {
      const input = $("#ytAuthUrl");
      try { input.select(); document.execCommand("copy"); toast(t("creds.tt_link_copied")); } catch (err) {}
    }
  }

  async function finishYouTubeAuth() {
    const pasted = ($("#ytRedirectPasted").value || "").trim();
    if (!pasted) { toast(t("creds.yt_need_redirect")); return; }
    const btn = $("#ytFinish");
    if (btn.classList.contains("busy")) return;
    const oldLabel = btn.textContent;
    btn.classList.add("busy");
    btn.textContent = t("creds.yt_finishing");
    try {
      const res = await api("/api/auth/youtube/complete", { method: "POST", body: { redirect: pasted } });
      $("#ytFlow").classList.add("hidden");
      $("#ytRedirectPasted").value = "";
      toast(res.message || t("creds.yt_connected"), 4600);
      await loadIntegrations();
      loadState();
    } catch (e) {
      toast(t("creds.yt_failed", { error: e.message }), 5600);
    } finally {
      btn.classList.remove("busy");
      btn.textContent = oldLabel;
    }
  }

  async function connectInstagram() {
    const btn = $("#igConnect");
    if (btn.classList.contains("busy")) return;
    const oldLabel = btn.textContent;
    btn.classList.add("busy");
    btn.textContent = t("creds.ig_connecting");
    try {
      const res = await api("/api/auth/instagram", {
        method: "POST",
        body: {
          app_id: ($("#igAppId").value || "").trim(),
          app_secret: ($("#igAppSecret").value || "").trim(),
          token: ($("#igToken").value || "").trim(),
          page_id: ($("#igPageId").value || "").trim(),
        },
      });
      toast(res.message || t("creds.ig_connected"), 4600);
      await loadIntegrations();
      loadState();
    } catch (e) {
      toast(t("creds.ig_failed", { error: e.message }), 5600);
    } finally {
      btn.classList.remove("busy");
      btn.textContent = oldLabel;
    }
  }

  // ------------------------------------------------------------------ //
  // Delete
  // ------------------------------------------------------------------ //
  function openConfirm(ids = null) {
    const list = (ids && ids.length ? ids : [...S.selectedIds]).filter((id) => clipById(id));
    if (!list.length) return;
    S.confirming = true;
    S.confirmIds = list;
    const title = $("#confirmTitle");
    const ok = $("#confirmOk");
    if (list.length === 1) {
      const c = clipById(list[0]);
      if (title) title.textContent = t("confirm.title");
      $("#confirmText").textContent = t("confirm.message", {
        kind: KIND_LABEL[c.kind] || c.title, map: mapName(c.map), dur: fmtDur(c.duration),
      });
      if (ok) ok.textContent = t("confirm.delete");
    } else {
      if (title) title.textContent = t("confirm.title_multi", { n: list.length });
      $("#confirmText").textContent = t("confirm.message_multi", { n: list.length });
      if (ok) ok.textContent = t("confirm.delete_multi", { n: list.length });
    }
    $("#confirmOverlay").classList.remove("hidden");
  }
  function closeConfirm() {
    S.confirming = false;
    S.confirmIds = [];
    $("#confirmOverlay").classList.add("hidden");
  }
  async function doDelete() {
    const ids = (S.confirmIds && S.confirmIds.length ? S.confirmIds : [...S.selectedIds]).slice();
    if (!ids.length) return closeConfirm();
    try {
      const res = await api("/api/clips/delete", { method: "POST", body: { ids } });
      for (const id of ids) S.selectedIds.delete(id);
      if (S.anchorId && ids.includes(S.anchorId)) S.anchorId = null;
      S.sig = "";
      closeConfirm();
      const n = Number(res.count || 0);
      toast(n > 1 ? t("toast.clips_deleted", { n }) : t("toast.clip_deleted"));
      loadState();
    } catch (e) {
      toast(t("toast.delete_failed", { error: e.message }));
    }
  }

  // ------------------------------------------------------------------ //
  // Events
  // ------------------------------------------------------------------ //
  function bindEvents() {
    const grid = $("#grid");
    grid.addEventListener("click", (ev) => {
      const card = ev.target.closest(".card");
      if (!card) return;
      selectClip(card.dataset.id, { range: ev.shiftKey, toggle: ev.ctrlKey || ev.metaKey });
    });
    grid.addEventListener("contextmenu", (ev) => {
      const card = ev.target.closest(".card");
      if (!card) return;
      ev.preventDefault();
      const id = card.dataset.id;
      if (!S.selectedIds.has(id)) {
        S.selectedIds.clear();
        S.selectedIds.add(id);
        S.anchorId = id;
        syncCardSelection();
        updateSelectionUI();
      }
      openConfirm();
    });
    grid.addEventListener("dblclick", (ev) => {
      const card = ev.target.closest(".card");
      if (card) openPlayer(card.dataset.id);
    });
    grid.addEventListener("keydown", (ev) => {
      const card = ev.target.closest(".card");
      if (!card) return;
      if (ev.key === "Enter") openPlayer(card.dataset.id);
      if (ev.key === " ") {
        ev.preventDefault();
        selectClip(card.dataset.id, { range: ev.shiftKey, toggle: ev.ctrlKey || ev.metaKey });
      }
    });

    $("#optAudio").addEventListener("change", (ev) => {
      const c = selectedClip();
      if (!c) return;
      S.overridesAudio[c.id] = ev.target.value;
      updateSelectionUI();
      S.sig = "";
      loadState();
    });
    $("#optFormat").addEventListener("change", (ev) => {
      const c = selectedClip();
      if (!c) return;
      S.overridesFormat[c.id] = ev.target.value;
      updateSelectionUI();
      S.sig = "";
      loadState();
    });

    $("#btnPlay").addEventListener("click", () => { const c = selectedClip(); if (c) openPlayer(c.id); });
    $("#btnHighlights").addEventListener("click", toggleHighlights);
    $("#btnTiktok").addEventListener("click", () => openPublish("tiktok"));
    $("#btnInstagram").addEventListener("click", () => openPublish("instagram"));
    $("#btnYoutube").addEventListener("click", () => openPublish("youtube"));
    $("#btnDelete").addEventListener("click", () => openConfirm());

    $("#conns").addEventListener("click", (ev) => {
      if (ev.target.closest("[data-creds]")) openCreds();
    });

    $("#playerClose").addEventListener("click", closePlayer);
    $("#playerOverlay").addEventListener("click", (ev) => { if (ev.target.id === "playerOverlay") closePlayer(); });
    $("#playerVideo").addEventListener("error", () => {
      const v = $("#playerVideo");
      if (!S.player || S.player.waiting || !v.getAttribute("src")) return;
      playerError(t("player.play_failed"));
    });
    $("#playerRetry").addEventListener("click", () => {
      if (S.player && S.player.clipId) openPlayer(S.player.clipId, true);
    });

    $("#pubClose").addEventListener("click", closePublish);
    $("#pubCancel").addEventListener("click", closePublish);
    $("#publishOverlay").addEventListener("click", (ev) => { if (ev.target.id === "publishOverlay") closePublish(); });
    $("#pubAi").addEventListener("click", aiTitle);
    $("#pubAiCtx").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); aiTitle(); }
    });
    $("#pubStudio").addEventListener("click", openPcUpload);
    $("#pubSubmit").addEventListener("click", submitPublish);
    $("#pubCaption").addEventListener("input", updatePubCount);
    $("#pubCaption").addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") { ev.preventDefault(); submitPublish(); }
    });

    $("#confirmCancel").addEventListener("click", closeConfirm);
    $("#confirmOk").addEventListener("click", doDelete);
    $("#confirmOverlay").addEventListener("click", (ev) => { if (ev.target.id === "confirmOverlay") closeConfirm(); });

    $("#btnSettings").addEventListener("click", openSettings);
    $("#setMicRefresh").addEventListener("click", loadMicDevices);
    $("#setOpenFolder").addEventListener("click", openClipsFolder);
    $("#setClose").addEventListener("click", closeSettings);
    $("#setCancel").addEventListener("click", closeSettings);
    $("#setSave").addEventListener("click", saveSettings);
    $("#settingsOverlay").addEventListener("click", (ev) => { if (ev.target.id === "settingsOverlay") closeSettings(); });
    $("#setLimit").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); saveSettings(); }
    });

    $("#btnCreds").addEventListener("click", openCreds);
    $("#credsClose").addEventListener("click", closeCreds);
    $("#credsDone").addEventListener("click", closeCreds);
    $("#credsOverlay").addEventListener("click", (ev) => { if (ev.target.id === "credsOverlay") closeCreds(); });
    $("#aiSave").addEventListener("click", saveAiSettings);
    $("#ttStart").addEventListener("click", startTikTokAuth);
    $("#ttFinish").addEventListener("click", finishTikTokAuth);
    $("#ttCopyUrl").addEventListener("click", copyTikTokUrl);
    $("#igConnect").addEventListener("click", connectInstagram);
    $("#ytStart").addEventListener("click", startYouTubeAuth);
    $("#ytFinish").addEventListener("click", finishYouTubeAuth);
    $("#ytCopyUrl").addEventListener("click", copyYouTubeUrl);
    $("#updateBtn").addEventListener("click", openUpdatePage);

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        if (!$("#confirmOverlay").classList.contains("hidden")) return closeConfirm();
        if (!$("#publishOverlay").classList.contains("hidden")) return closePublish();
        if (!$("#credsOverlay").classList.contains("hidden")) return closeCreds();
        if (!$("#settingsOverlay").classList.contains("hidden")) return closeSettings();
        if (!$("#playerOverlay").classList.contains("hidden")) return closePlayer();
        return;
      }
      if (ev.key !== "Delete") return;
      const tgt = ev.target;
      if (tgt && (tgt.tagName === "INPUT" || tgt.tagName === "TEXTAREA" || tgt.tagName === "SELECT" || tgt.isContentEditable)) return;
      for (const sel of ["#confirmOverlay", "#publishOverlay", "#credsOverlay", "#settingsOverlay", "#playerOverlay"]) {
        if (!$(sel).classList.contains("hidden")) return;
      }
      if (S.selectedIds.size > 0) { ev.preventDefault(); openConfirm(); }
    });

    // Tell the local app to shut down when the app window is really closed.
    // (Reloads also fire pagehide, but the app waits a few seconds and cancels if /api/state comes back.)
    window.addEventListener("pagehide", () => {
      try {
        const blob = new Blob([JSON.stringify({ closed: true })], { type: "application/json" });
        navigator.sendBeacon("/api/app_closed", blob);
      } catch (e) {}
    });
  }

  // ------------------------------------------------------------------ //
  // Update suggestion (one lightweight check at startup, cached server-side)
  // ------------------------------------------------------------------ //
  async function checkUpdate() {
    try {
      const res = await fetch("/api/update", { cache: "no-store" }).then((r) => r.json());
      const btn = $("#updateBtn");
      if (!res || !res.ok || !res.update_available) { if (btn) btn.classList.add("hidden"); return; }
      if (btn) {
        btn.textContent = "⬇ " + t("update.available", { version: res.latest });
        btn.title = t("update.tooltip");
        btn.classList.remove("hidden");
      }
    } catch (e) { /* offline: ignore */ }
  }

  async function openUpdatePage() {
    try {
      await api("/api/update/open", { method: "POST", body: {} });
    } catch (e) {
      toast(t("update.open_failed", { error: e.message }), 4200);
    }
  }

  function startPolling() {
    clearInterval(S.pollTimer);
    S.pollTimer = setInterval(() => {
      if (document.visibilityState === "visible") loadState();
    }, 1200);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") loadState(); });
  }

  (async () => {
    await loadI18n();
    bindEvents();
    loadState();
    checkUpdate();
    startPolling();
  })();
})();
