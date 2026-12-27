/* RoundReel — app UI logic (vanilla JS, no dependencies) */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);

  const MAP_NAMES = {
    de_mirage: "Mirage", de_inferno: "Inferno", de_dust2: "Dust 2", de_nuke: "Nuke",
    de_overpass: "Overpass", de_ancient: "Ancient", de_anubis: "Anubis", de_vertigo: "Vertigo",
    de_train: "Train", de_cache: "Cache", de_cbble: "Cobblestone", de_tuscan: "Tuscan",
    cs_office: "Office", cs_italy: "Italy", cs_agency: "Agency", cs_havana: "Havana",
  };
  const KIND_LABEL = { ace: "ACE", multi4: "4K", multi3: "3K", multi2: "2K", kill: "KILL" };
  const MODE_LABEL = { competitive: "Competitive", premier: "Premier", faceit: "FACEIT" };
  const PLATFORM_LABEL = { tiktok: "TikTok", instagram: "Instagram" };
  const AUDIO_OPTIONS = ["game", "mic", "mix", "mix_music"];

  const S = {
    state: null,
    clips: [],
    selectedId: null,
    overridesAudio: {},
    overridesFormat: {},
    sig: "",
    initialized: false,
    seenResults: {},
    player: null,          // {clipId, waiting, error}
    publishing: null,      // {platform, clipId}
    confirming: false,
    quota: null,           // {max_gb, used_bytes, used_gb}
    toastTimer: null,
    pollTimer: null,
    stale: false,
    pollFailures: 0,
  };

  // ------------------------------------------------------------------ //
  // Helpers
  // ------------------------------------------------------------------ //
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }
  function clipById(id) { return S.clips.find((c) => c.id === id) || null; }
  function selectedClip() { return S.selectedId ? clipById(S.selectedId) : null; }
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
  function modeLabel(m) { return MODE_LABEL[String(m || "").toLowerCase()] || (m ? String(m) : "Partida"); }
  function fmtLabel(fmt) { return fmt === "horizontal" ? "PC 16:9" : "Vertical 9:16"; }
  function audioText(c) {
    const a = currentAudio(c);
    if (a === "game") return "Solo audio del juego";
    if (a === "mic") return "Solo micrófono";
    if (a === "mix_music") return "Juego + Mic + Música";
    return "Juego + Micrófono";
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
      if (!st || st.ok === false) throw new Error("estado inválido");
      S.pollFailures = 0;
      applyState(st);
    } catch (e) {
      S.pollFailures++;
      if (S.pollFailures >= 3) {
        setStatus("err", "Sin conexión con la app… reintentando");
      }
    }
  }

  function applyState(st) {
    S.state = st;
    S.clips = st.clips || [];
    if (S.selectedId && !clipById(S.selectedId)) S.selectedId = null;
    updateStatus(st);
    updateConns(st);
    if (st.quota) { S.quota = st.quota; updateQuotaUI(); }
    updateGridIfNeeded();
    updateSelectionUI();
    updatePublishingState(st);
    detectResultToasts(st);
    updatePlayerFromState();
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
      return setStatus("busy", `Preparando grabación en ${mapName(s.map)}…`);
    }
    if (e.recording_active) {
      const ronda = live.round != null ? ` · ronda ${live.round}` : "";
      return setStatus("rec", `GRABANDO · ${map} · ${live.score_ct ?? 0}-${live.score_t ?? 0}${ronda} · ${live.kills ?? 0} kills`);
    }
    if (e.obs_error) return setStatus("err", `OBS: ${e.obs_error}`, e.obs_error);
    if (e.gsi_error) return setStatus("err", `GSI: ${e.gsi_error}`, e.gsi_error);
    if (s) return setStatus("busy", `Partida detectada en ${mapName(s.map)} · preparando…`);
    if (pending > 0) return setStatus("busy", `Creando clips… (${pending} tarea${pending === 1 ? "" : "s"} en cola)`);
    if (!e.cs2_running) {
      return setStatus("idle", "Abrí CS2 y jugá Competitive, Premier o FACEIT: se graba solo mientras esta app esté abierta");
    }
    if (live.in_match && !live.clippable) {
      return setStatus("warn", `No se graba: ${modeLabel(live.mode)} en ${mapName(live.map)} · solo Competitive, Premier o FACEIT`);
    }
    const age = e.last_gsi_age;
    if (live.in_match && live.clippable) {
      return setStatus("ok", `Partida detectada · ${mapName(live.map)} · ${live.phase === "warmup" ? "calentamiento" : `${live.score_ct ?? 0}-${live.score_t ?? 0}`}`);
    }
    if (age == null || age > 20) return setStatus("warn", "CS2 abierto — esperando datos del juego… (si no cambia, reiniciá CS2)");
    return setStatus("ok", "CS2 abierto — entrá a una partida para grabar");
  }

  function updateConns(st) {
    const wrap = $("#conns");
    const plats = st.platforms || {};
    const parts = [];
    for (const p of ["tiktok", "instagram"]) {
      const info = plats[p] || {};
      const on = !!info.configured;
      const label = p === "tiktok" ? "TikTok" : "IG";
      const title = info.detail || (on ? "Conectado" : "Sin conectar");
      parts.push(`<span class="chip ${on ? "on" : "off"}" title="${esc(title)}">${label}</span>`);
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
    for (const p of ["tiktok", "instagram"]) {
      const r = (c.post_results || {})[p];
      if (!r) continue;
      const label = p === "tiktok" ? "TikTok" : "IG";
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
      const sel = c.id === S.selectedId ? " selected" : "";
      const kindCls = c.kind === "ace" ? " ace" : (c.kind === "multi4" ? " multi4" : "");
      const pend = c.render_state === "rendering"
        ? `<span class="pmark st-busy">⏳ render</span>` : "";
      const err = c.render_state === "error"
        ? `<span class="pmark st-fail" title="${esc(c.render_error || "")}">⚠ error</span>` : "";
      const subBits = [];
      if (c.kills_count > 1) subBits.push(`${c.kills_count}K`);
      if (c.weapon) subBits.push(c.weapon);
      if (c.headshots > 0) subBits.push(`${c.headshots} HS`);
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

  function selectClip(id) {
    if (S.selectedId === id) return;
    S.selectedId = id;
    for (const card of document.querySelectorAll("#grid .card")) {
      card.classList.toggle("selected", card.dataset.id === id);
    }
    updateSelectionUI();
  }

  function updateSelectionUI() {
    const c = selectedClip();
    const has = !!c;
    $("#selTitle").textContent = has ? `${KIND_LABEL[c.kind] || c.title} en ${mapName(c.map)}` : "Seleccioná un clip";
    if (has) {
      const bits = [];
      bits.push(`${c.kills_count} kill${c.kills_count === 1 ? "" : "s"}`);
      if (c.headshots > 0) bits.push(`${c.headshots} HS`);
      bits.push(c.weapon || "gun");
      bits.push(modeLabel(c.mode));
      bits.push(audioText(c));
      bits.push(fmtLabel(currentFormat(c)));
      $("#selMeta").textContent = bits.join(" · ");
      $("#selEyebrow").textContent = c.auto_selected ? "CLIP SELECCIONADO · DESTACADO" : "CLIP SELECCIONADO";
    } else {
      $("#selMeta").textContent = "Un clic para seleccionar · doble clic para reproducir";
      $("#selEyebrow").textContent = "CLIP SELECCIONADO";
    }
    const selAudio = $("#optAudio"), selFormat = $("#optFormat");
    selAudio.disabled = !has;
    selFormat.disabled = !has;
    if (has) {
      selAudio.value = currentAudio(c);
      selFormat.value = currentFormat(c);
    }
    $("#btnPlay").disabled = !has;
    const hlBtn = $("#btnHighlights");
    if (hlBtn) {
      hlBtn.disabled = !has;
      hlBtn.classList.toggle("on", !!(has && c.highlight_cut));
      hlBtn.textContent = (has && c.highlight_cut) ? "✓ Highlights ON · desactivar" : "✂️ Acortar a highlights";
    }
    $("#btnTiktok").disabled = !has;
    $("#btnInstagram").disabled = !has;
    $("#btnDelete").disabled = !has;
    // music option availability
    const musicAvail = !!(S.state && S.state.defaults && S.state.defaults.music_available);
    const opt = selAudio.querySelector('option[value="mix_music"]');
    if (opt) {
      opt.disabled = !musicAvail;
      opt.textContent = musicAvail ? "Juego + Mic + Música" : "Juego + Mic + Música (sin música)";
    }
    if (has && !musicAvail && currentAudio(c) === "mix_music") {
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
    $("#playerTitle").textContent = `${KIND_LABEL[c.kind] || c.title} en ${mapName(c.map)} · ${c.weapon || ""}`;
    $("#playerMeta").textContent = `${c.kills_count} kill${c.kills_count === 1 ? "" : "s"}${c.headshots ? ` · ${c.headshots} HS` : ""} · ${fmtDur(displayDur(c))}${c.highlight_cut ? " · modo highlights ✂️" : ""} · ${audioText(c)} · ${fmtLabel(currentFormat(c))}`;
    $("#playerOverlay").classList.remove("hidden");
    setLoader("Preparando video…");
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
      setLoader("Renderizando clip… esto tarda unos segundos");
    } catch (e) {
      playerError(e.message || "No se pudo abrir el clip");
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
      if (c.render_state === "error") return playerError(c.render_error || "No se pudo renderizar el clip");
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
    btn.textContent = enable ? "Recortando…" : "Cambiando…";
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
        toast(`Highlights activados: ${fmtDur(oldDur)} → ${fmtDur(res.highlight_duration)} (tocá Reproducir para verlo)`, 4800);
      } else if (!enable) {
        toast("Highlights desactivados: vuelve el clip completo", 3600);
      }
      loadState();
    } catch (e) {
      btn.disabled = false;
      btn.textContent = oldLabel;
      toast("No se pudo cambiar el recorte: " + e.message, 4600);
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
      warn.innerHTML = `<b>${esc(PLATFORM_LABEL[platform])} no está conectado por API.</b> ${esc(info.detail || "Falta autorizar la cuenta.")}<br>
        ${platform === "tiktok" ? "Igual podés publicar desde la PC con <b>Abrir TikTok Studio (PC)</b>." : ""}
        Guía opcional de APIs en <b>docs/PUBLICAR.md</b> (repositorio de RoundReel en GitHub).`;
      submit.disabled = true;
    }
  }

  function openPublish(platform) {
    const c = selectedClip();
    if (!c) return;
    S.publishing = { platform, clipId: c.id };
    const isTt = platform === "tiktok";
    $("#pubLogo").textContent = isTt ? "TT" : "IG";
    $("#pubLogo").classList.toggle("ig", !isTt);
    $("#pubTitle").textContent = isTt ? "Subir a TikTok" : "Subir a Instagram";
    $("#pubSub").textContent = `${KIND_LABEL[c.kind] || c.title} · ${mapName(c.map)} · ${fmtDur(c.duration)} · ${c.weapon || ""}`;
    $("#pubOpts").textContent = `${audioText(c)}  ·  ${fmtLabel(currentFormat(c))}`;
    const ta = $("#pubCaption");
    ta.value = c.caption || "";
    updatePubCount();
    $("#pubAiNote").textContent = "";
    $("#pubAiCtx").value = "";
    $("#pubAi").classList.remove("spin");
    $("#pubAi").disabled = false;
    $("#pubSubmit").textContent = isTt ? "Publicar en TikTok" : "Publicar en Instagram";
    $("#pubSubmit").classList.remove("busy");
    const studioBtn = $("#pubStudio");
    studioBtn.classList.toggle("hidden", !isTt);
    studioBtn.disabled = false;
    studioBtn.textContent = "Abrir TikTok Studio (PC)";
    $("#pubPcHint").classList.toggle("hidden", !isTt);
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
    const warn = $("#pubWarn"), submit = $("#pubSubmit");
    if (!warn.classList.contains("hidden") && info.configured) refreshPublishWarn();
    if (warn.classList.contains("hidden") && !info.configured) refreshPublishWarn();
  }

  async function aiTitle() {
    if (!S.publishing) return;
    const { clipId } = S.publishing;
    const c = clipById(clipId);
    if (!c) return;
    const btn = $("#pubAi");
    btn.classList.add("spin");
    btn.disabled = true;
    const ctx = ($("#pubAiCtx").value || "").trim();
    $("#pubAiNote").textContent = ctx ? "Pensando un título con ese contexto…" : "Pensando un título…";
    try {
      const res = await api(`/api/clip/${encodeURIComponent(clipId)}/ai_title`, {
        method: "POST", body: { current: $("#pubCaption").value, context: ctx },
      });
      if (res.caption) {
        $("#pubCaption").value = res.caption;
        updatePubCount();
        $("#pubAiNote").textContent = res.source === "api" ? "Título generado con IA" : "Título generado con IA (estilo argentino)";
      }
    } catch (e) {
      $("#pubAiNote").textContent = "No se pudo generar el título";
      toast("No se pudo generar el título: " + e.message);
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
    if (!caption) { toast("Escribí un título antes de publicar"); return; }
    const submit = $("#pubSubmit");
    if (submit.classList.contains("busy") || submit.disabled) return;
    submit.classList.add("busy");
    const oldLabel = submit.textContent;
    submit.textContent = "Enviando…";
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
      toast(platform === "tiktok" ? "Subiendo a TikTok…" : "Subiendo a Instagram…");
      S.sig = "";
      loadState();
    } catch (e) {
      toast("No se pudo publicar: " + e.message, 4200);
      submit.classList.remove("busy");
      submit.textContent = oldLabel;
    }
  }

  async function openTikTokStudio() {
    if (!S.publishing || S.publishing.platform !== "tiktok") return;
    const { clipId } = S.publishing;
    const c = clipById(clipId);
    if (!c) return;
    const caption = $("#pubCaption").value.trim();
    if (!caption) { toast("Escribí un título antes de abrir TikTok Studio"); return; }
    const btn = $("#pubStudio");
    if (btn.disabled) return;
    btn.disabled = true;
    const oldLabel = btn.textContent;
    btn.textContent = "Preparando…";
    try {
      const res = await api(`/api/clip/${encodeURIComponent(clipId)}/studio`, {
        method: "POST",
        body: { caption, audio: currentAudio(c), format: currentFormat(c) },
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
          toast("TikTok Studio abierto. No se pudo copiar el título: pegalo a mano.", 5600);
        } else {
          toast("TikTok Studio abierto: arrastrá el clip al navegador y pegá el título (Ctrl+V).", 5800);
        }
      } else {
        toast("Renderizando el clip y abriendo TikTok Studio…", 4600);
      }
      S.sig = "";
      loadState();
    } catch (e) {
      btn.disabled = false;
      btn.textContent = oldLabel;
      toast("No se pudo abrir TikTok Studio: " + e.message, 4800);
    }
  }

  function detectResultToasts(st) {
    for (const c of (st.clips || [])) {
      for (const p of ["tiktok", "instagram"]) {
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
          if (r.mode === "inbox") toast(`📥 ${label}: el clip quedó en tu bandeja. Abrí la app y tocá Publicar.`, 5200);
          else toast(`✓ Publicado en ${label}`, 4200);
        } else if (r.status === "failed") {
          toast(`✕ ${label}: ${r.error || "no se pudo publicar"}`, 5600);
        } else if (r.status === "not_configured") {
          toast(`⚠ ${label} no está conectado`, 4200);
        }
      }
    }
  }

  // ------------------------------------------------------------------ //
  // Settings (clip storage limit)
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
    el.textContent = max > 0 ? `${fmtGB(used)} usados de ${max} GB` : `${fmtGB(used)} usados · sin límite`;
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
    sel.innerHTML = '<option value="default">Cargando micrófonos…</option>';
    try {
      const res = await api("/api/mics");
      const devices = Array.isArray(res.devices) ? res.devices : [];
      const cur = res.selected || "default";
      sel.innerHTML = devices.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("");
      if (!devices.some((d) => d.id === cur)) {
        sel.insertAdjacentHTML("beforeend", `<option value="${esc(cur)}">Micrófono actual (no disponible ahora)</option>`);
      }
      sel.value = cur;
      if (!sel.value && previous) sel.value = previous;
      sel.disabled = false;
      $("#setMicHint").textContent = res.obs_running
        ? "OBS está abierto: si cambiás el micrófono, guardá, cerrá OBS y reabrí RoundReel para aplicarlo."
        : "Se usa para tu voz en los clips (Juego + Micrófono). Se aplica en la próxima grabación.";
    } catch (e) {
      sel.innerHTML = '<option value="default">Micrófono predeterminado de Windows</option>';
      sel.disabled = false;
      $("#setMicHint").textContent = "No se pudieron listar los micrófonos; se usa el predeterminado de Windows.";
    }
  }

  function openSettings() {
    if (S.state && S.state.quota) S.quota = S.state.quota;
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
    if (!isFinite(v) || v < 0) { toast("Poné un número válido (0 o más)"); return; }
    const btn = $("#setSave");
    if (btn.classList.contains("busy")) return;
    const micSel = $("#setMic");
    const micId = (micSel && micSel.value) ? micSel.value : "default";
    btn.classList.add("busy");
    try {
      const res = await api("/api/settings", { method: "POST", body: { max_total_gb: v, mic_device_id: micId } });
      if (res.quota) { S.quota = res.quota; updateQuotaUI(); }
      closeSettings();
      S.sig = "";
      let msg = v === 0 ? "Límite desactivado: los clips no se borran por espacio"
                        : `Límite guardado: ${v} GB · si hace falta se borran los clips más viejos`;
      if (res.mic_needs_obs_restart) {
        msg = "Micrófono guardado · cerrá OBS y reabrí RoundReel para aplicarlo";
      } else if (res.mic_applied) {
        msg += ` · Micrófono: ${res.mic_name || micId}`;
      }
      toast(msg, 4600);
      loadState();
    } catch (e) {
      toast("No se pudo guardar: " + e.message);
    } finally {
      btn.classList.remove("busy");
    }
  }

  // ------------------------------------------------------------------ //
  // Delete
  // ------------------------------------------------------------------ //
  function openConfirm() {
    const c = selectedClip();
    if (!c) return;
    S.confirming = true;
    $("#confirmText").textContent = `Se borra el video de ${KIND_LABEL[c.kind] || c.title} en ${mapName(c.map)} (${fmtDur(c.duration)}) y no se puede recuperar.`;
    $("#confirmOverlay").classList.remove("hidden");
  }
  function closeConfirm() {
    S.confirming = false;
    $("#confirmOverlay").classList.add("hidden");
  }
  async function doDelete() {
    const c = selectedClip();
    if (!c) return closeConfirm();
    try {
      await api(`/api/clip/${encodeURIComponent(c.id)}/delete`, { method: "POST", body: {} });
      S.selectedId = null;
      S.sig = "";
      closeConfirm();
      toast("Clip eliminado");
      loadState();
    } catch (e) {
      toast("No se pudo eliminar: " + e.message);
    }
  }

  // ------------------------------------------------------------------ //
  // Events
  // ------------------------------------------------------------------ //
  function bindEvents() {
    const grid = $("#grid");
    grid.addEventListener("click", (ev) => {
      const card = ev.target.closest(".card");
      if (card) selectClip(card.dataset.id);
    });
    grid.addEventListener("dblclick", (ev) => {
      const card = ev.target.closest(".card");
      if (card) openPlayer(card.dataset.id);
    });
    grid.addEventListener("keydown", (ev) => {
      const card = ev.target.closest(".card");
      if (!card) return;
      if (ev.key === "Enter") openPlayer(card.dataset.id);
      if (ev.key === " ") { ev.preventDefault(); selectClip(card.dataset.id); }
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

    $("#btnPlay").addEventListener("click", () => { if (S.selectedId) openPlayer(S.selectedId); });
    $("#btnHighlights").addEventListener("click", toggleHighlights);
    $("#btnTiktok").addEventListener("click", () => openPublish("tiktok"));
    $("#btnInstagram").addEventListener("click", () => openPublish("instagram"));
    $("#btnDelete").addEventListener("click", openConfirm);

    $("#playerClose").addEventListener("click", closePlayer);
    $("#playerOverlay").addEventListener("click", (ev) => { if (ev.target.id === "playerOverlay") closePlayer(); });
    $("#playerVideo").addEventListener("error", () => {
      const v = $("#playerVideo");
      if (!S.player || S.player.waiting || !v.getAttribute("src")) return;
      playerError("No se pudo reproducir el video. Probá de nuevo.");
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
    $("#pubStudio").addEventListener("click", openTikTokStudio);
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
    $("#setClose").addEventListener("click", closeSettings);
    $("#setCancel").addEventListener("click", closeSettings);
    $("#setSave").addEventListener("click", saveSettings);
    $("#settingsOverlay").addEventListener("click", (ev) => { if (ev.target.id === "settingsOverlay") closeSettings(); });
    $("#setLimit").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); saveSettings(); }
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape") return;
      if (!$("#confirmOverlay").classList.contains("hidden")) return closeConfirm();
      if (!$("#publishOverlay").classList.contains("hidden")) return closePublish();
      if (!$("#settingsOverlay").classList.contains("hidden")) return closeSettings();
      if (!$("#playerOverlay").classList.contains("hidden")) return closePlayer();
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

  function startPolling() {
    clearInterval(S.pollTimer);
    S.pollTimer = setInterval(() => {
      if (document.visibilityState === "visible") loadState();
    }, 1200);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") loadState(); });
  }

  bindEvents();
  loadState();
  startPolling();
})();
