/* Speak Studio: Native desktop application frontend with 3D satellite constellation,
   Speak.exe WebView2 bridge, Command Palette (Ctrl+K), auto-saving Settings, and SSE telemetry. */
(function () {
  "use strict";

  const params = new URLSearchParams(window.location.search);
  const TOKEN = params.get("token") || "";
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  const VIEW_TITLES = {
    overview: "Observatory",
    history: "History",
    dictionary: "Dictionary",
    snippets: "Snippets",
    styles: "App styles",
    meetings: "Meetings",
    engines: "Engines",
    settings: "Settings",
  };

  const SAMPLES = {
    en: { lang: "en", text: "Uh I think we should send the launch plan on Tuesday, no wait, Wednesday morning. New line Bullet point review Salesforce tickets. Bullet point notify Mette." },
    da: { lang: "da", text: "Øh jeg tænker vi skal sende tilbuddet til, altså, Lars på fredag, nej vent, torsdag eftermiddag. Ny linje Punkt opdater prislisten. Punkt tjek lageret." },
    de: { lang: "de", text: "Äh ich glaube, wir brauchen drei, nein warte, vier neue Kassen für die Filiale. Neue Zeile Aufzählungspunkt Liefertermin prüfen." },
    fr: { lang: "fr", text: "Euh est-ce que vous pouvez, vous pouvez me rappeler lundi, non attends, mardi matin ? Nouvelle ligne Puce vérifier la commande." },
  };

  let state = null;
  let activeView = "overview";
  let historyFilter = { search: "", language: "" };
  let historyItems = [];
  let selectedHistoryId = null;
  let activeMeetingFile = null;
  let currentBars = new Array(18).fill(0.06);
  let targetBars = new Array(18).fill(0.06);
  let liveLevel = 0.0;
  let isCapturingAudio = false;
  let toastTimer = null;
  let savedTimer = null;

  let starfieldHandle = null;
  let satelliteHandle = null;
  let dumbbellHandle = null;
  let acousticLoop = null;
  let ctxRowItem = null;
  let paletteIndex = 0;

  // ---------- Native Windows Host Bridge (Speak.exe WebView2 / pywebview) ----------
  function hasWebView2() {
    return !!(window.chrome && window.chrome.webview && typeof window.chrome.webview.postMessage === "function");
  }

  function hasPyWebView() {
    return !!(window.pywebview && window.pywebview.api);
  }

  function isNativeFrame() {
    return params.get("frame") === "native" || hasWebView2() || hasPyWebView();
  }

  function sendNative(cmd) {
    if (hasWebView2()) {
      window.chrome.webview.postMessage(cmd);
      return true;
    }
    if (hasPyWebView()) {
      const api = window.pywebview.api;
      if (cmd === "minimize" && api.minimize) { api.minimize(); return true; }
      if (cmd === "maximize" && api.toggle_maximize) { api.toggle_maximize(); return true; }
      if (cmd === "close" && api.hide_to_tray) { api.hide_to_tray(); return true; }
      if (cmd === "quit" && api.quit_app) { api.quit_app(); return true; }
      if (cmd.startsWith("theme:") && api.set_theme) { api.set_theme(cmd.slice(6)); return true; }
    }
    return false;
  }

  // ---------- REST Helpers ----------
  function headers() {
    const h = { "Content-Type": "application/json" };
    if (TOKEN) h["X-Speak-Token"] = TOKEN;
    return h;
  }

  async function apiGet(path) {
    const sep = path.includes("?") ? "&" : "?";
    const url = TOKEN ? `${path}${sep}token=${encodeURIComponent(TOKEN)}` : path;
    const res = await fetch(url, { headers: headers() });
    if (!res.ok) throw new Error(`Request failed (${res.status})`);
    return res.json();
  }

  async function apiPost(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: headers(),
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function showToast(message) {
    const el = document.getElementById("toast");
    el.textContent = message;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 2800);
  }

  function flashSaved() {
    const el = document.getElementById("status-saved");
    if (!el) return;
    el.hidden = false;
    clearTimeout(savedTimer);
    savedTimer = setTimeout(() => { el.hidden = true; }, 1800);
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtTime(iso) {
    return iso ? iso.replace("T", " ").slice(0, 16) : "";
  }

  function fmtTimer(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  // ---------- Orbital Satellite Constellation & Acoustic Horizon ----------
  function initObservatoryGraphics() {
    const XW = window.XWSpace;
    if (!XW) return;

    const sfCanvas = document.getElementById("hero-starfield");
    if (sfCanvas && !starfieldHandle && XW.starfield) {
      starfieldHandle = XW.starfield(sfCanvas, {
        pointerTarget: document.querySelector(".sv-sat-stage"),
        count: 130,
      });
    }

    const orbitCanvas = document.getElementById("hero-orbit");
    if (orbitCanvas && !satelliteHandle && window.SpeakSatellites) {
      satelliteHandle = window.SpeakSatellites.create(orbitCanvas, {
        host: document.querySelector(".sv-sat-stage"),
        creditEl: document.getElementById("hero-credit"),
        onSelect: (slot) => {
          historyFilter.language = slot.key;
          document.querySelectorAll("[data-lang-filter]").forEach((btn) => {
            btn.setAttribute("aria-pressed", String(btn.dataset.langFilter === slot.key));
          });
          setView("history");
          showToast(`Filtered history to ${slot.name}.`);
        },
      });
    }

    const waveCanvas = document.getElementById("waveform-canvas");
    if (waveCanvas && !acousticLoop && XW.canvasLoop) {
      acousticLoop = XW.canvasLoop(waveCanvas, drawOrbitalAcoustic);
    }
  }

  function drawOrbitalAcoustic(ctx, frame) {
    const w = frame.w;
    const h = frame.h;
    if (!w || !h) return;
    const cx = w * 0.5;
    const cy = h * 0.5;
    const baseR = Math.min(w, h) * 0.27;

    const cs = getComputedStyle(document.documentElement);
    const copper = cs.getPropertyValue("--palette-copper").trim() || "#e0a07a";
    const info = cs.getPropertyValue("--status-info").trim() || "#8cc3d9";
    const lunar = cs.getPropertyValue("--palette-lunar").trim() || "#d3d9d4";
    const line = cs.getPropertyValue("--canvas-line").trim() || "#3a4752";

    const n = currentBars.length;
    for (let i = 0; i < n; i++) {
      const tgt = isCapturingAudio ? targetBars[i] : 0.06;
      currentBars[i] += (tgt - currentBars[i]) * (reducedMotion.matches ? 1 : 0.28);
    }

    ctx.strokeStyle = line;
    ctx.lineWidth = 1;
    [1.0, 1.48].forEach((mult, idx) => {
      ctx.save();
      ctx.setLineDash(idx === 1 ? [2, 5] : []);
      ctx.beginPath();
      ctx.arc(cx, cy, baseR * mult, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    });

    const rays = 36;
    const rot = frame.t * (isCapturingAudio ? 0.24 : 0.05);
    for (let i = 0; i < rays; i++) {
      const band = currentBars[i < n ? i : (rays - 1 - i)];
      const idleBreath = 0.06 + 0.03 * Math.sin(frame.t * 1.8 + i * 0.35);
      const amp = Math.max(idleBreath, band);
      const ang = rot + (i / rays) * Math.PI * 2;
      const r0 = baseR * 0.68;
      const r1 = r0 + amp * baseR * 1.05;
      ctx.strokeStyle = isCapturingAudio ? (amp > 0.38 ? copper : info) : lunar;
      ctx.globalAlpha = isCapturingAudio ? 0.92 : 0.52;
      ctx.lineWidth = isCapturingAudio ? 2 : 1.4;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(ang) * r0, cy + Math.sin(ang) * r0);
      ctx.lineTo(cx + Math.cos(ang) * r1, cy + Math.sin(ang) * r1);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    ctx.strokeStyle = isCapturingAudio ? copper : info;
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.arc(cx, cy, baseR * (0.48 + liveLevel * 0.14), 0, Math.PI * 2);
    ctx.stroke();

    const orbAng = frame.t * (isCapturingAudio ? 1.5 : 0.45) - Math.PI * 0.5;
    ctx.fillStyle = isCapturingAudio ? copper : info;
    ctx.beginPath();
    ctx.arc(cx + Math.cos(orbAng) * baseR * 1.48, cy + Math.sin(orbAng) * baseR * 1.48, 2.8, 0, Math.PI * 2);
    ctx.fill();
  }

  function updateStepper(stage, data) {
    const order = ["capture", "stt", "llm", "insert"];
    const idx = stage === "done" ? 99 : order.indexOf(stage);
    document.querySelectorAll("#pipeline-stepper .sv-step").forEach((el, i) => {
      el.classList.remove("is-active", "is-done");
      if (stage === "idle") return;
      if (i < idx) el.classList.add("is-done");
      else if (i === idx) el.classList.add("is-active");
    });

    const totalEl = document.getElementById("stage-total-ms");
    if (stage === "capture") {
      totalEl.textContent = "Listening";
      document.getElementById("step-ms-capture").textContent = "Recording";
    } else if (stage === "stt") {
      totalEl.textContent = "Transcribing";
      document.getElementById("step-ms-stt").textContent = "Running";
    } else if (stage === "llm") {
      totalEl.textContent = "Polishing";
      if (data?.stt_ms != null) document.getElementById("step-ms-stt").textContent = `${data.stt_ms} ms`;
      document.getElementById("step-ms-llm").textContent = "Running";
    } else if (stage === "insert") {
      totalEl.textContent = "Inserting";
      if (data?.llm_ms != null) {
        document.getElementById("step-ms-llm").textContent = data.used_llm ? `${data.llm_ms} ms` : "Skipped";
      }
    } else if (stage === "done" && data) {
      totalEl.textContent = `${(data.total_ms / 1000).toFixed(2)} s`;
      document.getElementById("step-ms-capture").textContent = "Done";
      document.getElementById("step-ms-stt").textContent = `${data.stt_ms} ms`;
      document.getElementById("step-ms-llm").textContent = data.used_llm ? `${data.llm_ms} ms` : "Skipped";
      document.getElementById("step-ms-insert").textContent = `${data.insert_ms} ms`;
      if (satelliteHandle && data.language) satelliteHandle.ping(data.language);
    }
  }

  // ---------- View Navigation ----------
  function setView(viewName) {
    if (!VIEW_TITLES[viewName]) return;
    activeView = viewName;
    document.querySelectorAll(".sv-view").forEach((el) => {
      el.hidden = el.dataset.view !== viewName;
    });
    document.querySelectorAll(".sv-nav__item").forEach((btn) => {
      if (btn.dataset.nav === viewName) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    document.getElementById("page-title").textContent = VIEW_TITLES[viewName];

    if (viewName === "overview") refreshOverview();
    else if (viewName === "history") refreshHistory();
    else if (viewName === "dictionary") refreshDictionary();
    else if (viewName === "snippets") refreshSnippets();
    else if (viewName === "styles") refreshStyles();
    else if (viewName === "meetings") refreshMeetings();
    else if (viewName === "engines") refreshModels();
    else if (viewName === "settings") fillSettingsForm();
  }

  // ---------- State Rendering ----------
  function renderState(s) {
    state = s;
    const cfg = s.config || {};
    const theme = cfg.theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", theme);

    const loadEl = document.getElementById("loading-banner");
    if (s.loading && s.loading.loading) {
      loadEl.hidden = false;
      document.getElementById("loading-title").textContent = s.loading.stage || "Preparing models";
      document.getElementById("loading-text").textContent = "Runs locally on CPU with zero network calls.";
    } else {
      loadEl.hidden = true;
    }

    // Status bar & rail engine card
    const dot = document.getElementById("status-dot");
    const word = document.getElementById("status-word");
    dot.className = "sv-status-dot";
    if (s.recording) {
      dot.classList.add("sv-status-dot--rec");
      word.textContent = s.recording_mode === "command" ? "Voice command" : "Listening";
      updateStepper("capture");
    } else if (s.processing) {
      dot.classList.add("sv-status-dot--warn");
      word.textContent = "Processing";
    } else if (s.loading && s.loading.loading) {
      dot.classList.add("sv-status-dot--warn");
      word.textContent = "Loading";
    } else {
      dot.classList.add("sv-status-dot--ok");
      word.textContent = "Ready";
    }

    const sttShort = s.engine === "parakeet" ? "Parakeet TDT v3" : `Whisper ${cfg.whisper_model || "medium"}`;
    const provShort = s.cloud_provider_short || "Cloud";
    const isLocalCustom = s.cloud_provider === "custom" && /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])/i.test(s.cloud_custom_base_url || "");
    const cloudOffline = s.ai_mode === "cloud" && s.internet_online === false;
    const llmShort = cloudOffline
      ? "AI off (no internet)"
      : (s.ai_mode === "cloud"
          ? `${provShort} (${s.cloud_model || "auto"})`
          : (s.ai_mode === "local" ? (s.llm_model || "gemma4-e2b") : "AI off"));
    document.getElementById("rail-engine-name").textContent = sttShort;
    document.getElementById("status-engine").textContent = s.engine_label || sttShort;
    document.getElementById("status-llm").textContent = llmShort;
    document.getElementById("step-label-stt").textContent = sttShort;
    document.getElementById("step-label-llm").textContent = llmShort;

    const privEl = document.getElementById("status-privacy");
    if (privEl) {
      if (cloudOffline) {
        privEl.textContent = "Offline · Cloud AI switched off";
        privEl.className = "data sv-muted";
      } else if (s.ai_mode === "cloud" && isLocalCustom) {
        privEl.textContent = "Local endpoint · on-device";
        privEl.className = "data sv-muted";
      } else if (s.ai_mode === "cloud") {
        privEl.textContent = `Cloud AI (${provShort}) · text-only`;
        privEl.className = "data sv-status-cloud";
      } else {
        privEl.textContent = "Offline · 0 cloud calls";
        privEl.className = "data sv-muted";
      }
    }
    const heroTele = document.getElementById("hero-telemetry-line");
    if (heroTele) {
      if (s.ai_mode === "cloud" && !cloudOffline && !isLocalCustom) {
        heroTele.textContent = `ORBITAL TELEMETRY · ${provShort.toUpperCase()} CLOUD (TEXT-ONLY)`;
      } else {
        heroTele.textContent = "ORBITAL TELEMETRY · 0 CLOUD CALLS";
      }
    }

    const liveStrip = document.getElementById("live-transcript-strip");
    if (liveStrip && !s.recording && !s.processing) {
      liveStrip.hidden = true;
    }

    const fg = s.foreground || {};
    document.getElementById("status-fg").textContent = `Target: ${fg.exe || "desktop"} (${fg.style || "clean"})`;
    document.getElementById("spec-style").textContent = `${fg.profile || "Default"} (${fg.style || "clean"})`;
    document.getElementById("spec-cmd").textContent = `Command: ${s.command_hotkey || "CTRL+ALT+E"}`;

    const modeLabel = (s.hotkey_mode || "hold") === "hold" ? "hold" : "tap";
    document.getElementById("topbar-hotkey").textContent = `Hotkey: ${s.hotkey || "<"} (${modeLabel})`;

    const dictBtn = document.getElementById("btn-dictate");
    dictBtn.textContent = s.recording ? "Stop" : "Dictate";
    document.getElementById("deck-status-title").textContent = s.recording
      ? (s.recording_mode === "command" ? "Voice command" : "Listening")
      : (s.processing ? "Processing" : "Acoustic horizon");
    isCapturingAudio = !!(s.recording || document.getElementById("btn-mic-test").getAttribute("aria-pressed") === "true");

    const tele = document.getElementById("hero-telemetry-line");
    if (tele) tele.textContent = `ORBITAL TELEMETRY · ${sttShort.toUpperCase()} · ${llmShort.toUpperCase()}`;

    // Populate both top-bar mic dropdown and Settings mic dropdown
    populateMicSelect(document.getElementById("top-mic-select"), s.devices || [], cfg.mic_device);
    populateMicSelect(document.getElementById("set-mic"), s.devices || [], cfg.mic_device);

    // Show exact resolved physical microphone name (so user knows which mic Windows Default points to)
    const activeMic = s.active_mic || {};
    const activeMicName = activeMic.name || "Windows default microphone";
    const activeMicLabel = activeMic.fallback ? `${activeMicName} (fallback)` : activeMicName;
    const activeMicApi = activeMic.api ? ` (${activeMic.api})` : "";
    const satMicEl = document.getElementById("sat-active-mic");
    if (satMicEl) satMicEl.textContent = activeMicLabel;
    const mtDevEl = document.getElementById("mictest-device-name");
    if (mtDevEl) mtDevEl.textContent = `${activeMicLabel}${activeMicApi}`;
    const topMicWrap = document.querySelector(".sv-top-mic");
    if (topMicWrap) topMicWrap.title = `Active microphone: ${activeMicLabel}${activeMicApi}`;

    // Sync Test mic button + live test strip with backend state
    const micBtn = document.getElementById("btn-mic-test");
    const testing = !!s.mic_testing;
    if (micBtn) {
      micBtn.setAttribute("aria-pressed", String(testing));
      micBtn.textContent = testing ? "Stop test" : "Test mic";
    }
    const mtBanner = document.getElementById("mictest-banner");
    if (mtBanner) mtBanner.hidden = !testing;
    isCapturingAudio = !!(s.recording || testing);

    const meetBtn = document.getElementById("btn-meeting-toggle");
    if (meetBtn) meetBtn.textContent = s.meeting_recording ? "Stop meeting" : "Record meeting";

    if (activeView === "settings") {
      fillSettingsForm();
    }
  }

  function populateMicSelect(sel, devices, activeDevice) {
    if (!sel) return;
    const prev = sel.dataset.sig || "";
    const sig = JSON.stringify([devices.map((d) => [d.id, d.name, d.api]), activeDevice]);
    if (prev === sig) return;
    sel.dataset.sig = sig;
    sel.innerHTML = `<option value="">Windows default microphone</option>` + devices
      .map((d) => `<option value="${esc(d.name)}">${esc(d.name)}${d.is_default ? " (default)" : ""}</option>`)
      .join("");
    let matched = "";
    if (activeDevice != null && activeDevice !== "") {
      const target = String(activeDevice).toLowerCase();
      const found = devices.find((d) =>
        d.name.toLowerCase() === target ||
        String(d.id) === String(activeDevice) ||
        d.name.slice(0, 26).toLowerCase() === target.slice(0, 26)
      );
      matched = found ? found.name : "";
    }
    sel.value = matched;
  }

  // ---------- Overview ----------
  async function refreshOverview() {
    const [analytics, history] = await Promise.all([
      apiGet("/api/analytics"),
      apiGet("/api/history?limit=12"),
    ]);

    document.getElementById("stat-words").textContent = (analytics.total_words || 0).toLocaleString();
    document.getElementById("stat-words-today").textContent = `${(analytics.today_words || 0).toLocaleString()} today`;
    const minsSaved = analytics.minutes_saved ?? analytics.time_saved_min ?? 0;
    const avgWpm = Math.round(analytics.speaking_wpm ?? analytics.avg_wpm ?? 0);
    document.getElementById("stat-saved").textContent = Number(minsSaved).toFixed(1);
    document.getElementById("stat-wpm").textContent = `${avgWpm} WPM`;
    document.getElementById("stat-latency").textContent = ((analytics.median_total_ms || 0) / 1000).toFixed(2);
    document.getElementById("stat-stt-median").textContent = `STT ${analytics.median_stt_ms || 0} ms`;
    document.getElementById("stat-fastpath").textContent = Math.round(analytics.fast_path_pct || 0);
    document.getElementById("nav-history-count").textContent = analytics.total_dictations || 0;

    const byLang = analytics.by_language || [];
    if (satelliteHandle) {
      satelliteHandle.update(byLang, analytics.fast_path_pct || 75);
    }

    // Recent dictations feed
    const recEl = document.getElementById("recent-list");
    const items = history.items || [];
    if (!items.length) {
      recEl.innerHTML = `<p class="sv-empty">No dictations yet. Press your hotkey in any app to speak.</p>`;
    } else {
      recEl.innerHTML = items.map((item) => `
        <article class="sv-row-item sv-row-item--click" data-item-id="${item.id}">
          <div class="sv-row-item__top">
            <div class="sv-row-item__meta">
              <span class="data">${esc(fmtTime(item.created_at))}</span>
              <span class="sv-tag">${esc(item.language.toUpperCase())}</span>
              <span class="sv-tag">${esc(item.style)}</span>
              <span class="data xw-num">${(item.total_ms / 1000).toFixed(2)} s</span>
            </div>
            <button type="button" class="xw-btn xw-btn--ghost xw-btn--sm" data-copy-id="${item.id}">Copy</button>
          </div>
          <p class="sv-row-item__text sv-selectable">${esc(item.final_text)}</p>
        </article>
      `).join("");
      recEl.querySelectorAll("[data-copy-id]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          const hit = items.find((x) => String(x.id) === btn.dataset.copyId);
          if (hit) copyText(hit.final_text);
        });
      });
      recEl.querySelectorAll("[data-item-id]").forEach((row) => {
        const hit = items.find((x) => String(x.id) === row.dataset.itemId);
        if (!hit) return;
        row.addEventListener("contextmenu", (e) => openContextMenu(e, hit));
      });
    }

    // Latency stacked bars
    const chartEl = document.getElementById("latency-chart");
    const lats = analytics.recent_latencies || [];
    if (!lats.length) {
      chartEl.innerHTML = `<p class="sv-empty">Latency bars appear after your first dictation.</p>`;
    } else {
      const maxMs = Math.max(400, ...lats.map((x) => x.total_ms || 1));
      chartEl.innerHTML = lats.map((x) => {
        const sttPct = Math.max(5, Math.round((x.stt_ms / maxMs) * 100));
        const llmPct = Math.round((x.llm_ms / maxMs) * 100);
        return `
          <div class="sv-chart-col" title="STT ${x.stt_ms} ms, AI ${x.llm_ms} ms, Total ${x.total_ms} ms">
            ${llmPct > 0 ? `<div class="sv-chart-seg sv-chart-seg--llm" style="height:${llmPct}%"></div>` : ""}
            <div class="sv-chart-seg sv-chart-seg--stt" style="height:${sttPct}%"></div>
          </div>
        `;
      }).join("");
    }

    // Compact horizontal language bars
    const langEl = document.getElementById("lang-breakdown");
    const map = {};
    byLang.forEach((x) => { map[x.language] = x.words || 0; });
    const rows = [
      { key: "en", name: "English", words: map.en || 0 },
      { key: "da", name: "Danish", words: map.da || 0 },
      { key: "de", name: "German", words: map.de || 0 },
      { key: "fr", name: "French", words: map.fr || 0 },
    ].sort((a, b) => b.words - a.words);
    const maxW = Math.max(1, ...rows.map((r) => r.words));
    langEl.innerHTML = rows.map((r) => `
      <div class="sv-lang-row">
        <span>${r.name}</span>
        <div class="sv-lang-track"><div class="sv-lang-fill sv-lang-fill--${r.key}" style="width:${Math.round((r.words / maxW) * 100)}%"></div></div>
        <span class="data xw-num sv-muted">${r.words}</span>
      </div>
    `).join("");
  }

  async function copyText(text) {
    try {
      await apiPost("/api/actions/copy", { text });
      showToast("Copied to clipboard.");
    } catch {
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(text);
        showToast("Copied to clipboard.");
      }
    }
  }

  // ---------- History Master-Detail ----------
  async function refreshHistory() {
    const q = new URLSearchParams({ limit: "120" });
    if (historyFilter.search) q.set("search", historyFilter.search);
    if (historyFilter.language) q.set("language", historyFilter.language);
    const data = await apiGet(`/api/history?${q.toString()}`);
    historyItems = data.items || [];
    document.getElementById("nav-history-count").textContent = data.total || 0;
    document.getElementById("history-status").textContent = `${data.total || 0} dictation${data.total === 1 ? "" : "s"}`;

    const el = document.getElementById("history-list");
    if (!historyItems.length) {
      el.innerHTML = `<p class="sv-empty">No matching dictations found.</p>`;
      renderHistoryInspector(null);
      return;
    }

    if (!historyItems.some((x) => x.id === selectedHistoryId)) {
      selectedHistoryId = historyItems[0].id;
    }

    el.innerHTML = historyItems.map((item) => `
      <article class="sv-row-item sv-row-item--click${item.id === selectedHistoryId ? " is-selected" : ""}" data-hist-id="${item.id}">
        <div class="sv-row-item__top">
          <div class="sv-row-item__meta">
            <span class="data">${esc(fmtTime(item.created_at))}</span>
            <span class="sv-tag">${esc(item.language.toUpperCase())}</span>
            <span class="sv-tag">${esc(item.style)}</span>
            <span class="data xw-num">${(item.total_ms / 1000).toFixed(2)} s</span>
          </div>
          <span class="data sv-muted">${esc(item.target_app || "")}</span>
        </div>
        <p class="sv-row-item__text">${esc(item.final_text)}</p>
      </article>
    `).join("");

    el.querySelectorAll("[data-hist-id]").forEach((row) => {
      const hit = historyItems.find((x) => String(x.id) === row.dataset.histId);
      if (!hit) return;
      row.addEventListener("click", () => {
        selectedHistoryId = hit.id;
        el.querySelectorAll(".sv-row-item").forEach((r) => r.classList.toggle("is-selected", r === row));
        renderHistoryInspector(hit);
      });
      row.addEventListener("contextmenu", (e) => openContextMenu(e, hit));
    });

    const active = historyItems.find((x) => x.id === selectedHistoryId) || historyItems[0];
    renderHistoryInspector(active);
  }

  function renderHistoryInspector(item) {
    const meta = document.getElementById("insp-meta");
    const body = document.getElementById("history-inspector-body");
    if (!item) {
      meta.textContent = "None";
      body.innerHTML = `<p class="sv-empty">Select any dictation on the left to inspect or teach corrections.</p>`;
      return;
    }
    meta.textContent = `#${item.id} · ${item.language.toUpperCase()}`;
    body.innerHTML = `
      <div class="sv-row-item__meta">
        <span class="sv-tag">${esc(item.model || item.engine)}</span>
        <span class="sv-tag">${esc(item.style)}</span>
        <span class="data">STT ${item.stt_ms} ms</span>
        <span class="data">AI ${item.llm_ms} ms</span>
        <span class="data">Total ${(item.total_ms / 1000).toFixed(2)} s</span>
      </div>
      <div class="sv-input-group">
        <label class="sv-field-label" for="insp-text">Final text (edit any word to teach dictionary)</label>
        <textarea id="insp-text" class="sv-textarea" rows="6">${esc(item.final_text)}</textarea>
      </div>
      ${item.raw_text && item.raw_text !== item.final_text ? `
        <div class="sv-input-group">
          <span class="sv-field-label">Raw speech transcript</span>
          <p class="sv-row-item__raw sv-selectable">${esc(item.raw_text)}</p>
        </div>
      ` : ""}
      <div class="sv-row-item__actions">
        <button type="button" class="xw-btn xw-btn--primary xw-btn--sm" id="insp-save-teach">Save &amp; teach</button>
        <button type="button" class="xw-btn xw-btn--secondary xw-btn--sm" id="insp-copy">Copy text</button>
        <button type="button" class="xw-btn xw-btn--ghost xw-btn--sm" id="insp-delete">Delete</button>
      </div>
    `;
    document.getElementById("insp-copy").addEventListener("click", () => copyText(document.getElementById("insp-text").value));
    document.getElementById("insp-save-teach").addEventListener("click", async () => {
      const updated = document.getElementById("insp-text").value.trim();
      if (!updated) return;
      const res = await apiPost("/api/history/teach", { id: item.id, final_text: updated });
      const n = (res.learned || []).length;
      showToast(n ? `Saved and learned ${n} word${n === 1 ? "" : "s"}.` : "Saved edit.");
      refreshHistory();
    });
    document.getElementById("insp-delete").addEventListener("click", async () => {
      await apiPost("/api/history/delete", { id: item.id });
      showToast("Deleted dictation.");
      refreshHistory();
    });
  }

  // ---------- Dictionary ----------
  async function refreshDictionary() {
    const snap = await apiGet("/api/dictionary");
    const words = snap.words || [];
    const corrs = snap.corrections || [];
    document.getElementById("nav-dict-count").textContent = words.length;
    document.getElementById("dict-words-count").textContent = `${words.length} word${words.length === 1 ? "" : "s"}`;
    document.getElementById("dict-corr-count").textContent = `${corrs.length} rule${corrs.length === 1 ? "" : "s"}`;

    const wEl = document.getElementById("dict-words-list");
    wEl.innerHTML = words.length
      ? words.map((w) => `
          <div class="sv-row-item">
            <div class="sv-row-item__top">
              <div class="sv-row-item__meta">
                <strong class="sv-row-item__text">${esc(w.word)}</strong>
                <span class="data">${w.uses || 0} uses</span>
              </div>
              <button type="button" class="xw-btn xw-btn--ghost xw-btn--sm" data-rm-word="${esc(w.word)}">Remove</button>
            </div>
          </div>
        `).join("")
      : `<p class="sv-empty">No personal words yet. Add names or terms above.</p>`;
    wEl.querySelectorAll("[data-rm-word]").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiPost("/api/dictionary/remove", { word: b.dataset.rmWord });
        refreshDictionary();
      });
    });

    const cEl = document.getElementById("dict-corr-list");
    cEl.innerHTML = corrs.length
      ? corrs.map((c) => `
          <div class="sv-row-item">
            <div class="sv-row-item__top">
              <div class="sv-row-item__meta">
                <span class="data">${esc(c.heard)}</span>
                <span>-&gt;</span>
                <strong class="sv-row-item__text">${esc(c.word)}</strong>
                <span class="sv-tag">${c.active ? "Active" : "Learning"} (${c.count})</span>
              </div>
              <button type="button" class="xw-btn xw-btn--ghost xw-btn--sm" data-rm-corr="${esc(c.heard)}">Remove</button>
            </div>
          </div>
        `).join("")
      : `<p class="sv-empty">No learned mishearings yet. Edit a word in History to teach Speak.</p>`;
    cEl.querySelectorAll("[data-rm-corr]").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiPost("/api/dictionary/correction/remove", { heard: b.dataset.rmCorr });
        refreshDictionary();
      });
    });
  }

  // ---------- Snippets ----------
  async function refreshSnippets() {
    const data = await apiGet("/api/snippets");
    const items = data.items || [];
    const el = document.getElementById("snippets-list");
    el.innerHTML = items.length
      ? items.map((s) => `
          <div class="sv-row-item">
            <div class="sv-row-item__top">
              <div class="sv-row-item__meta">
                <strong class="sv-row-item__text">${esc(s.trigger)}</strong>
                <span class="sv-tag">${esc(s.match_mode)}</span>
                <span class="sv-tag">${esc(s.category)}</span>
                <span class="data">${s.uses || 0} uses</span>
              </div>
              <button type="button" class="xw-btn xw-btn--ghost xw-btn--sm" data-del-snip="${s.id}">Delete</button>
            </div>
            <p class="sv-row-item__raw sv-selectable">${esc(s.expansion)}</p>
          </div>
        `).join("")
      : `<p class="sv-empty">No snippets yet.</p>`;
    el.querySelectorAll("[data-del-snip]").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiPost("/api/snippets/delete", { id: Number(b.dataset.delSnip) });
        refreshSnippets();
      });
    });
  }

  // ---------- App Styles ----------
  async function refreshStyles() {
    const data = await apiGet("/api/styles");
    const items = data.items || [];
    const el = document.getElementById("styles-list");
    el.innerHTML = items.map((s) => `
      <div class="sv-row-item">
        <div class="sv-row-item__top">
          <div class="sv-row-item__meta">
            <strong class="sv-row-item__text">${esc(s.name)}</strong>
            <span class="sv-tag">${esc(s.style)}</span>
            <span class="data">${esc(s.match_pattern)}</span>
          </div>
          <button type="button" class="xw-btn xw-btn--ghost xw-btn--sm" data-del-style="${esc(s.id)}">Remove</button>
        </div>
        ${s.prompt_note ? `<p class="sv-row-item__raw">${esc(s.prompt_note)}</p>` : ""}
      </div>
    `).join("");
    el.querySelectorAll("[data-del-style]").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiPost("/api/styles/delete", { id: b.dataset.delStyle });
        refreshStyles();
      });
    });
  }

  // ---------- Meetings ----------
  async function refreshMeetings() {
    const data = await apiGet("/api/meetings");
    document.getElementById("meeting-folder-label").textContent = data.folder || "";
    const prof = data.profile || {};
    document.getElementById("voice-profile-status").textContent = prof.enrolled
      ? `Voice enrolled (${prof.date || "ready"})`
      : "No voice sample";
    const statusCopy = document.getElementById("meeting-status-copy");
    if (data.recording) statusCopy.textContent = "Recording microphone and call audio...";
    else if (data.progress && data.progress.active) statusCopy.textContent = data.progress.stage || "Transcribing meeting...";
    else statusCopy.textContent = "Captures mic and call audio locally.";

    const listEl = document.getElementById("meetings-list");
    const items = data.items || [];
    listEl.innerHTML = items.length
      ? items.map((m) => `
          <div class="sv-row-item sv-row-item--click${m.filename === activeMeetingFile ? " is-selected" : ""}" data-meeting-file="${esc(m.filename)}">
            <strong class="sv-row-item__text">${esc(m.title)}</strong>
            <div class="sv-row-item__meta">
              <span class="data">${esc(m.date)}</span>
              <span class="data">${esc(m.duration)}</span>
            </div>
          </div>
        `).join("")
      : `<p class="sv-empty">No meeting transcripts yet.</p>`;
    listEl.querySelectorAll("[data-meeting-file]").forEach((row) => {
      row.addEventListener("click", () => openMeeting(row.dataset.meetingFile));
    });
  }

  async function openMeeting(filename) {
    activeMeetingFile = filename;
    const item = await apiGet(`/api/meetings/item/${encodeURIComponent(filename)}`);
    document.getElementById("meeting-reader-title").textContent = item.title || filename;

    const renameBar = document.getElementById("meeting-rename-bar");
    const sel = document.getElementById("rename-old");
    if ((item.speakers || []).length) {
      renameBar.hidden = false;
      sel.innerHTML = item.speakers.map((sp) => `<option value="${esc(sp)}">${esc(sp)}</option>`).join("");
    } else {
      renameBar.hidden = true;
    }

    const reader = document.getElementById("meeting-reader");
    const summaryHtml = item.summary ? `<div class="sv-meeting-summary sv-selectable">${esc(item.summary).replace(/\n/g, "<br>")}</div>` : "";
    const turnsHtml = (item.turns || []).length
      ? item.turns.map((t) => `
          <div class="sv-meeting-turn">
            <span class="sv-meeting-turn__who">${esc(t.speaker)}</span>
            <span class="sv-selectable">${esc(t.text)}</span>
          </div>
        `).join("")
      : `<pre class="sv-row-item__raw sv-selectable">${esc(item.markdown || "")}</pre>`;
    reader.innerHTML = `
      <div class="sv-meeting-meta">
        <span>Date: ${esc(item.date)}</span>
        <span>Duration: ${esc(item.duration)}</span>
        <span>Speakers: ${esc((item.speakers || []).join(", ") || "Unknown")}</span>
      </div>
      ${summaryHtml}${turnsHtml}
    `;
  }

  // ---------- Engines & Benchmark ----------
  async function refreshModels() {
    const data = await apiGet("/api/models");
    const XW = window.XWSpace;
    const dbEl = document.getElementById("engine-dumbbell");
    if (dbEl && XW && XW.dumbbell && !dumbbellHandle) {
      dumbbellHandle = XW.dumbbell(dbEl, {
        names: ["Parakeet TDT v3", "Whisper medium"],
        suffix: " s",
        max: 12,
        items: [
          { name: "English short", a: 0.79, b: 10.8 },
          { name: "French short", a: 0.63, b: 11.6 },
          { name: "German short", a: 0.78, b: 10.2 },
          { name: "Danish short", a: 0.73, b: 10.4 },
        ],
      });
    }

    const sttEl = document.getElementById("stt-models-list");
    sttEl.innerHTML = (data.stt || []).map((m) => `
      <div class="sv-row-item${m.active ? " sv-model-active" : ""}">
        <div class="sv-row-item__top">
          <div class="sv-row-item__meta">
            <strong class="sv-row-item__text">${esc(m.name)}</strong>
            ${m.active ? `<span class="sv-tag sv-tag--active">Active</span>` : ""}
            ${m.tag ? `<span class="sv-tag">${esc(m.tag)}</span>` : ""}
            <span class="data">${esc(m.size)}</span>
          </div>
          <div class="sv-row-item__actions">
            <button type="button" class="xw-btn ${m.active ? "xw-btn--ghost" : "xw-btn--secondary"} xw-btn--sm" data-use-stt="${esc(m.id)}" ${m.active ? "disabled" : ""}>
              ${m.active ? "In use" : (m.installed ? "Use model" : "Download")}
            </button>
          </div>
        </div>
        <p class="sv-row-item__raw">${esc(m.description)}</p>
      </div>
    `).join("");

    sttEl.querySelectorAll("[data-use-stt]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.useStt;
        if (id === "parakeet") await apiPost("/api/settings", { stt_engine: "parakeet" });
        else if (id.startsWith("whisper:")) await apiPost("/api/settings", { stt_engine: "whisper", whisper_model: id.split(":")[1] });
        showToast("Switching speech engine locally...");
      });
    });

    const llmEl = document.getElementById("llm-models-list");
    llmEl.innerHTML = (data.llm || []).map((m) => `
      <div class="sv-row-item${m.active ? " sv-model-active" : ""}">
        <div class="sv-row-item__top">
          <div class="sv-row-item__meta">
            <strong class="sv-row-item__text">${esc(m.name)}</strong>
            ${m.active ? `<span class="sv-tag sv-tag--active">Active</span>` : ""}
            ${m.tag ? `<span class="sv-tag">${esc(m.tag)}</span>` : ""}
            <span class="data">${esc(m.size)}</span>
          </div>
          <div class="sv-row-item__actions">
            <button type="button" class="xw-btn ${m.active ? "xw-btn--ghost" : "xw-btn--secondary"} xw-btn--sm" data-use-llm="${esc(m.id)}" ${m.active ? "disabled" : ""}>
              ${m.active ? "In use" : (m.installed ? "Use model" : "Download")}
            </button>
          </div>
        </div>
        <p class="sv-row-item__raw">${esc(m.description)}</p>
      </div>
    `).join("");

    llmEl.querySelectorAll("[data-use-llm]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.useLlm;
        if (id === "off") await apiPost("/api/settings", { ai_mode: "off" });
        else await apiPost("/api/settings", { ai_mode: "local", local_model: id });
        showToast("Updating local AI cleanup model...");
      });
    });
  }

  // ---------- Settings & Custom Hotkeys (Auto-Saving) ----------
  function fillSettingsForm() {
    if (!state || !state.config) return;
    const c = state.config;
    document.getElementById("set-hotkey").value = c.hotkey || "<";
    document.getElementById("set-hotkey-mode").value = c.hotkey_mode || "hold";
    document.getElementById("set-command-hotkey").value = c.command_hotkey || "CTRL+ALT+E";
    document.getElementById("set-learn-hotkey").value = c.learn_hotkey || "CTRL+ALT+L";
    document.getElementById("set-silence").value = c.auto_stop_silence_seconds || 0;
    document.getElementById("set-instant-mic").checked = !!c.instant_mic;
    document.getElementById("set-sound-cues").checked = !!c.sound_cues;
    document.getElementById("set-hud-pos").value = c.hud_position || "bottom";
    document.getElementById("set-paste-mode").value = c.paste_mode || "auto";
    document.getElementById("set-hud-enabled").checked = !!c.hud_enabled;
    document.getElementById("set-hud-idle").checked = !!c.hud_idle_bar;
    document.getElementById("set-restore-clip").checked = !!c.restore_clipboard;
    document.getElementById("set-autostart").checked = !!c.launch_at_login;
    const aiMode = c.ai_mode || "local";
    document.getElementById("set-ai-mode").value = aiMode;
    document.getElementById("set-local-model").value = c.local_model || "gemma4-e2b";
    const cloudProv = c.cloud_provider || state.cloud_provider || "gemini";
    const provSel = document.getElementById("set-cloud-provider");
    if (provSel) provSel.value = cloudProv;
    const activeCloudModel = (c.cloud_provider_models && c.cloud_provider_models[cloudProv]) || c.cloud_model || "";
    syncCloudProviderUI(cloudProv, state.cloud_models || [], activeCloudModel);
    const meetCloudEl = document.getElementById("set-meeting-cloud-ai");
    if (meetCloudEl) meetCloudEl.checked = !!c.meeting_cloud_ai;
    document.getElementById("set-live-transcription").checked = c.live_transcription !== false;
    syncAiModeBoxes(aiMode);
    document.getElementById("set-language").value = c.language || "";
    const defStyle = c.default_style || "clean";
    document.getElementById("set-default-style").value = defStyle;
    const gEl = document.getElementById("set-fmt-greetings");
    const pEl = document.getElementById("set-fmt-paragraphs");
    const sEl = document.getElementById("set-fmt-signoffs");
    const nEl = document.getElementById("set-default-style-note");
    if (gEl) gEl.checked = c.format_greeting_breaks !== false;
    if (pEl) pEl.checked = c.format_auto_paragraphs !== false;
    if (sEl) sEl.checked = c.format_signoff_breaks !== false;
    if (nEl && document.activeElement !== nEl) nEl.value = c.default_style_note || "";
    syncStandardFormattingBox(aiMode, defStyle);
    document.getElementById("set-pk-threads").value = c.parakeet_threads || 6;
    document.getElementById("set-llm-threads").value = c.llm_threads || 6;
    document.getElementById("set-fastpath").checked = !!c.llm_fast_path;
    document.getElementById("set-app-styles").checked = !!c.app_styles_enabled;
    document.getElementById("set-snippets").checked = !!c.snippets_enabled;
    populateMicSelect(document.getElementById("top-mic-select"), state.devices || [], c.mic_device);
    populateMicSelect(document.getElementById("set-mic"), state.devices || [], c.mic_device);
    renderHotkeysList();
  }

  function getProviderMeta(providerId) {
    const list = (state && state.cloud_providers) || [];
    const found = list.find((p) => p.id === providerId);
    if (found) return found;
    return {
      id: providerId || "gemini",
      name: providerId === "openai" ? "OpenAI" : (providerId === "claude" ? "Anthropic Claude" : (providerId === "deepseek" ? "DeepSeek" : (providerId === "custom" ? "Custom (OpenAI-compatible)" : "Google Gemini"))),
      short_name: providerId || "Gemini",
      default_model: providerId === "gemini" ? "auto" : "",
      key_placeholder: "Paste API key",
      requires_key: providerId !== "custom",
      supports_auto: providerId === "gemini",
      vault_target: `Speak:${providerId}ApiKey`,
      models: [],
    };
  }

  function syncCloudProviderUI(providerId, liveModels, selectedModel) {
    const prov = providerId || "gemini";
    const meta = getProviderMeta(prov);
    const isCustom = prov === "custom";
    const customRow = document.getElementById("cloud-custom-row");
    const selectGroup = document.getElementById("cloud-model-select-group");
    if (customRow) customRow.hidden = !isCustom;
    if (selectGroup) selectGroup.hidden = isCustom;

    const modelLabel = document.getElementById("cloud-model-label");
    if (modelLabel) modelLabel.textContent = `${meta.short_name} model (preset or live synced)`;

    const keyLabel = document.getElementById("cloud-key-label");
    if (keyLabel) {
      const optNote = isCustom ? " (optional for Ollama / LM Studio)" : "";
      keyLabel.textContent = `${meta.short_name} API key${optNote} · ${meta.vault_target}`;
    }
    const keyInp = document.getElementById("set-cloud-key");
    if (keyInp) keyInp.placeholder = meta.key_placeholder || "Paste API key";

    const keyInfo = (state && state.cloud_keys && state.cloud_keys[prov]) || null;
    const keyBadge = document.getElementById("cloud-key-badge");
    if (keyBadge) {
      const hasKey = !!(keyInfo && keyInfo.set);
      if (hasKey) {
        keyBadge.textContent = keyInfo.storage || "Encrypted in vault";
        keyBadge.className = "sv-tag sv-tag--active";
      } else if (!meta.requires_key) {
        keyBadge.textContent = "Optional (localhost)";
        keyBadge.className = "sv-tag";
      } else {
        keyBadge.textContent = "Not stored";
        keyBadge.className = "sv-tag sv-tag--danger";
      }
    }

    if (isCustom) {
      const urlEl = document.getElementById("set-cloud-base-url");
      const cmEl = document.getElementById("set-cloud-custom-model");
      const dlEl = document.getElementById("cloud-custom-models-list");
      const c = (state && state.config) || {};
      if (urlEl && document.activeElement !== urlEl) urlEl.value = c.cloud_custom_base_url || "";
      if (cmEl && document.activeElement !== cmEl) cmEl.value = selectedModel || "";
      if (dlEl && Array.isArray(liveModels)) {
        dlEl.innerHTML = liveModels.map((m) => `<option value="${esc(m.id)}"></option>`).join("");
      }
    } else {
      populateCloudModels(prov, liveModels, selectedModel || meta.default_model);
    }
  }

  function populateCloudModels(providerId, liveModels, selected) {
    const sel = document.getElementById("set-cloud-model");
    if (!sel) return;
    const meta = getProviderMeta(providerId);
    const presets = Array.isArray(meta.models) ? meta.models : [];
    const seen = new Set();
    const all = [];
    const pushItem = (m) => {
      if (!m || !m.id || seen.has(m.id)) return;
      seen.add(m.id);
      all.push(m);
    };
    if (meta.supports_auto) {
      pushItem({ id: "auto", name: "Auto (fastest available Flash-Lite)" });
    }
    if (liveModels && liveModels.length) {
      liveModels.forEach(pushItem);
    }
    presets.forEach(pushItem);
    if (selected && !seen.has(selected)) {
      pushItem({ id: selected, name: selected });
    }
    const sig = JSON.stringify([providerId, all.map((x) => x.id), selected]);
    if (sel.dataset.sig !== sig) {
      sel.dataset.sig = sig;
      sel.innerHTML = all.map((m) => `<option value="${esc(m.id)}">${esc(m.name)}${m.id !== "auto" && m.name !== m.id ? ` (${esc(m.id)})` : ""}</option>`).join("");
    }
    sel.value = selected || meta.default_model || (all[0] && all[0].id) || "";
  }

  function syncAiModeBoxes(aiMode) {
    const localBox = document.getElementById("ai-local-box");
    const cloudBox = document.getElementById("ai-cloud-box");
    if (localBox) localBox.hidden = aiMode !== "local";
    if (cloudBox) cloudBox.hidden = aiMode !== "cloud";
    const fp = document.getElementById("set-fastpath");
    if (fp) fp.disabled = aiMode === "off";
    const styleEl = document.getElementById("set-default-style");
    syncStandardFormattingBox(aiMode, styleEl ? styleEl.value : "clean");
  }

  function syncStandardFormattingBox(aiMode, defaultStyle) {
    const aiOff = aiMode === "off";
    const isVerbatim = defaultStyle === "verbatim";
    const isStructured = defaultStyle === "clean" || defaultStyle === "formal";
    const disableBreaks = aiOff || isVerbatim || !isStructured;
    for (const id of ["set-fmt-greetings", "set-fmt-paragraphs", "set-fmt-signoffs"]) {
      const el = document.getElementById(id);
      if (el) el.disabled = disableBreaks;
    }
    const noteEl = document.getElementById("set-default-style-note");
    if (noteEl) noteEl.disabled = aiOff || isVerbatim;
    const hint = document.getElementById("std-format-hint");
    if (hint) {
      if (aiOff) hint.textContent = "Enable Local AI or Cloud AI to use smart formatting.";
      else if (isVerbatim) hint.textContent = "Verbatim inserts raw speech without AI formatting.";
      else if (!isStructured) hint.textContent = "Compact style selected. Paragraph toggles apply to Clean and Formal.";
      else hint.textContent = "Applies when no app rule matches.";
    }
  }

  function renderHotkeysList() {
    const el = document.getElementById("custom-hotkeys-list");
    if (!el || !state) return;
    const statuses = state.hotkey_status || [];
    const custom = (state.config && state.config.custom_hotkeys) || [];

    const coreRows = statuses
      .filter((h) => Number(h.id) < 100 && h.name !== "Dictation (US <)")
      .map((h) => `
        <div class="sv-row-item">
          <div class="sv-row-item__top">
            <div class="sv-row-item__meta">
              <strong class="sv-row-item__text">${esc(h.name)}</strong>
              <span class="data">${esc(h.hotkey)}</span>
              <span class="sv-tag ${h.active ? "sv-tag--active" : "sv-tag--danger"}">${h.active ? "Active" : "Conflict"}</span>
            </div>
            <span class="caption sv-muted">Core</span>
          </div>
          ${h.error ? `<p class="sv-row-item__raw">${esc(h.error)}</p>` : ""}
        </div>
      `);

    const customRows = custom.map((c) => {
      const st = statuses.find((h) => h.hotkey === c.hotkey && h.name === c.name);
      const badge = st ? (st.active ? `<span class="sv-tag sv-tag--active">Active</span>` : `<span class="sv-tag sv-tag--danger">Conflict</span>`) : `<span class="sv-tag">Saved</span>`;
      const detail = c.param ? `${c.action}: ${c.param}` : c.action;
      return `
        <div class="sv-row-item">
          <div class="sv-row-item__top">
            <div class="sv-row-item__meta">
              <strong class="sv-row-item__text">${esc(c.name)}</strong>
              <span class="data">${esc(c.hotkey)}</span>
              <span class="sv-tag">${esc(detail)}</span>
              ${badge}
            </div>
            <button type="button" class="xw-btn xw-btn--ghost xw-btn--sm" data-del-hk="${esc(c.id)}">Remove</button>
          </div>
        </div>
      `;
    });

    el.innerHTML = [...coreRows, ...customRows].join("") || `<p class="sv-empty">No hotkeys registered yet.</p>`;
    el.querySelectorAll("[data-del-hk]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await apiPost("/api/hotkeys/delete", { id: btn.dataset.delHk });
        showToast("Custom hotkey removed.");
        renderState(await apiGet("/api/state"));
      });
    });
  }

  async function savePartialSettings(patch) {
    try {
      await apiPost("/api/settings", patch);
      flashSaved();
    } catch (err) {
      showToast(err.message);
    }
  }

  function formatCapturedKey(e) {
    if (["Control", "Shift", "Alt", "Meta"].includes(e.key)) return "";
    const parts = [];
    if (e.ctrlKey) parts.push("CTRL");
    if (e.altKey) parts.push("ALT");
    if (e.shiftKey && e.key !== "<" && e.key !== ">") parts.push("SHIFT");
    let k = e.key;
    if (k === " ") k = "SPACE";
    else if (k === "Escape") return "";
    else if (k.length === 1) k = k === "<" || k === ">" ? k : k.toUpperCase();
    else k = k.toUpperCase();
    parts.push(k);
    return parts.join("+");
  }

  function wireKeyRecorder(btn) {
    const input = document.getElementById(btn.dataset.recordTarget);
    if (!input) return;
    btn.addEventListener("click", () => {
      const orig = btn.textContent;
      btn.textContent = "Press...";
      btn.classList.add("is-listening");
      const onKey = (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (e.key === "Escape") { cleanup(); return; }
        const combo = formatCapturedKey(e);
        if (!combo) return;
        input.value = combo;
        input.dispatchEvent(new Event("change", { bubbles: true }));
        cleanup();
      };
      const cleanup = () => {
        btn.textContent = orig;
        btn.classList.remove("is-listening");
        window.removeEventListener("keydown", onKey, true);
      };
      window.addEventListener("keydown", onKey, true);
    });
  }

  // ---------- Command Palette (Ctrl+K) ----------
  function buildCommands() {
    const cmds = [
      { label: "Start or stop dictation", hint: state?.hotkey || "<", run: () => apiPost("/api/actions/dictate/toggle") },
      { label: "Toggle microphone test", hint: "Audio", run: () => document.getElementById("btn-mic-test").click() },
      { label: "Switch speech engine (Parakeet / Whisper)", hint: "Engines", run: async () => {
        const nxt = state?.engine === "parakeet" ? "whisper" : "parakeet";
        await savePartialSettings({ stt_engine: nxt });
        showToast(`Switching to ${nxt}...`);
      }},
      { label: "Toggle local AI cleanup on / off", hint: state?.ai_mode === "local" ? "On" : "Off", run: async () => {
        const nxt = state?.ai_mode === "local" ? "off" : "local";
        await savePartialSettings({ ai_mode: nxt });
        showToast(nxt === "local" ? "Local AI cleanup enabled." : "Local AI cleanup turned off (raw STT).");
      }},
      { label: "Toggle dark / light colour theme", hint: "Theme", run: () => document.getElementById("theme-toggle").click() },
      { label: "Add custom hotkey", hint: "Settings", run: () => { setView("settings"); switchSettingsTab("hotkeys"); } },
      { label: "Record or stop meeting", hint: state?.meeting_hotkey || "CTRL+ALT+M", run: () => apiPost("/api/meetings/toggle") },
    ];
    Object.entries(VIEW_TITLES).forEach(([k, title], idx) => {
      cmds.push({ label: `Go to ${title}`, hint: `Ctrl+${idx + 1}`, run: () => setView(k) });
    });
    cmds.push({ label: "Hide Speak Studio to tray", hint: "Close", run: () => sendNative("close") });
    cmds.push({ label: "Quit Speak completely", hint: "Ctrl+Q", run: async () => { await apiPost("/api/actions/quit"); sendNative("quit"); } });
    return cmds;
  }

  function openPalette() {
    const back = document.getElementById("cmd-palette");
    const inp = document.getElementById("cmd-palette-input");
    back.hidden = false;
    inp.value = "";
    paletteIndex = 0;
    renderPaletteList("");
    inp.focus();
  }

  function closePalette() {
    document.getElementById("cmd-palette").hidden = true;
  }

  function renderPaletteList(query) {
    const q = query.trim().toLowerCase();
    const list = document.getElementById("cmd-palette-list");
    const matches = buildCommands().filter((c) => !q || c.label.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q));
    paletteIndex = Math.max(0, Math.min(paletteIndex, Math.max(0, matches.length - 1)));
    list.innerHTML = matches.map((c, i) => `
      <li>
        <button type="button" class="sv-palette__item${i === paletteIndex ? " is-focused" : ""}" data-cmd-idx="${i}">
          <span>${esc(c.label)}</span>
          <span class="sv-palette__hint data">${esc(c.hint)}</span>
        </button>
      </li>
    `).join("") || `<li class="sv-empty">No matching commands.</li>`;
    list._matches = matches;
    list.querySelectorAll("[data-cmd-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cmd = matches[Number(btn.dataset.cmdIdx)];
        closePalette();
        if (cmd) cmd.run();
      });
    });
  }

  // ---------- Custom Context Menu ----------
  function openContextMenu(e, item) {
    e.preventDefault();
    e.stopPropagation();
    ctxRowItem = item;
    const menu = document.getElementById("ctx-menu");
    menu.hidden = false;
    const x = Math.min(window.innerWidth - 200, e.clientX);
    const y = Math.min(window.innerHeight - 140, e.clientY);
    menu.style.left = `${x}px`;
    menu.style.top = `${y}px`;
  }

  function closeContextMenu() {
    document.getElementById("ctx-menu").hidden = true;
    ctxRowItem = null;
  }

  function switchSettingsTab(name) {
    document.querySelectorAll(".sv-subtab").forEach((t) => {
      t.setAttribute("aria-selected", String(t.dataset.stab === name));
    });
    document.querySelectorAll(".sv-stab-panel").forEach((p) => {
      p.hidden = p.dataset.stabPanel !== name;
    });
  }

  // ---------- SSE Stream ----------
  function connectEvents() {
    const url = TOKEN ? `/api/events?token=${encodeURIComponent(TOKEN)}` : "/api/events";
    const es = new EventSource(url);
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "state") renderState(msg.data);
        else if (msg.type === "engine_loading") {
          if (state) { state.loading = msg.data; renderState(state); }
        } else if (msg.type === "audio_level") {
          targetBars = msg.data.bars || targetBars;
          liveLevel = msg.data.level || 0;
          isCapturingAudio = true;
          document.getElementById("deck-timer").textContent = fmtTimer(msg.data.elapsed_s || 0);
          const pct = Math.min(100, Math.round(liveLevel * 100));
          const sigEl = document.getElementById("deck-signal-level");
          if (sigEl) sigEl.textContent = pct === 0 ? "Signal: 0% (check mute)" : `Signal: ${pct}%`;
          const mtFill = document.getElementById("mictest-meter-fill");
          const mtLvl = document.getElementById("mictest-level");
          const mtHint = document.getElementById("mictest-hint");
          if (mtFill) mtFill.style.transform = `scaleX(${Math.max(0, Math.min(1, pct / 100))})`;
          if (mtLvl) mtLvl.textContent = `${pct}%`;
          if (mtHint) mtHint.textContent = pct === 0 ? "No signal yet (check mute or switch mic above)" : "Live audio detected";
        } else if (msg.type === "live_transcript") {
          const strip = document.getElementById("live-transcript-strip");
          const badge = document.getElementById("live-chunks-badge");
          const txt = document.getElementById("live-transcript-text");
          if (strip && badge && txt) {
            strip.hidden = false;
            badge.textContent = `Live · ${msg.data.chunks} chunk${msg.data.chunks === 1 ? "" : "s"}`;
            txt.textContent = msg.data.text || "Listening...";
          }
        } else if (msg.type === "pipeline_stage") {
          updateStepper(msg.data.stage, msg.data);
        } else if (msg.type === "dictation") {
          showToast(`Inserted ${msg.data.word_count} words in ${(msg.data.total_ms / 1000).toFixed(2)} s.`);
          if (satelliteHandle && msg.data.language) satelliteHandle.ping(msg.data.language);
          if (activeView === "overview") refreshOverview();
          if (activeView === "history") refreshHistory();
        } else if (msg.type === "dictionary_updated") {
          document.getElementById("nav-dict-count").textContent = (msg.data.words || []).length;
          if (activeView === "dictionary") refreshDictionary();
        } else if (msg.type === "models_updated") {
          if (activeView === "engines") refreshModels();
        } else if (msg.type === "meeting_progress" || msg.type === "meeting_done") {
          if (activeView === "meetings") refreshMeetings();
        } else if (msg.type === "toast") {
          showToast(msg.data.title || msg.data.text || "Notice");
        }
      } catch {}
    };
  }

  // ---------- Native Frame Drag, Resize, & Desktop Hardening ----------
  function initNativeChrome() {
    if (isNativeFrame()) {
      document.body.classList.add("sv-native-frame");
    }

    const titlebar = document.getElementById("app-titlebar");
    titlebar.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      if (e.target.closest("button, input, select, a")) return;
      sendNative("drag");
    });
    titlebar.addEventListener("dblclick", (e) => {
      if (e.target.closest("button, input, select, a")) return;
      sendNative("maximize");
    });

    document.getElementById("win-min").addEventListener("click", () => sendNative("minimize"));
    const maxBtn = document.getElementById("win-max");
    maxBtn.addEventListener("click", () => sendNative("maximize"));
    document.getElementById("win-close").addEventListener("click", () => sendNative("close"));

    window.addEventListener("sv:window-state", (ev) => {
      const isMax = !!(ev.detail && ev.detail.maximized);
      maxBtn.title = isMax ? "Restore down" : "Maximize";
      maxBtn.setAttribute("aria-label", isMax ? "Restore window" : "Maximize window");
      maxBtn.innerHTML = isMax
        ? `<svg viewBox="0 0 12 12" aria-hidden="true"><rect x="2" y="3.5" width="6.5" height="6.5" rx="0.8"/><path d="M4 3.5V2h6v6h-1.5"/></svg>`
        : `<svg viewBox="0 0 12 12" aria-hidden="true"><rect x="2.2" y="2.2" width="7.6" height="7.6" rx="1"/></svg>`;
    });

    document.querySelectorAll("[data-resize]").forEach((grip) => {
      grip.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        sendNative(`resize:${grip.dataset.resize}`);
      });
    });

    // Native file picker return hook from Speak.exe
    window.addEventListener("sv:audio-picked", async (ev) => {
      const path = ev.detail;
      if (!path) return;
      try {
        await apiPost("/api/meetings/transcribe-file", { path });
        showToast("Queued audio file for offline transcription.");
        refreshMeetings();
      } catch (err) {
        showToast(err.message);
      }
    });

    // Suppress default browser context menu everywhere
    document.addEventListener("contextmenu", (e) => {
      if (!e.target.closest("input, textarea")) {
        e.preventDefault();
      }
    });
    document.addEventListener("click", closeContextMenu);

    // Block browser-only shortcuts & wire desktop app shortcuts
    window.addEventListener("keydown", (e) => {
      if (e.key === "F5" || ((e.ctrlKey || e.metaKey) && ["r", "p", "s", "o", "u"].includes(e.key.toLowerCase()))) {
        e.preventDefault();
        return;
      }
      if (e.altKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
        e.preventDefault();
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        const back = document.getElementById("cmd-palette");
        if (back.hidden) openPalette();
        else closePalette();
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key === ",") {
        e.preventDefault();
        setView("settings");
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setView("history");
        document.getElementById("history-search").focus();
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "q") {
        e.preventDefault();
        apiPost("/api/actions/quit").finally(() => sendNative("quit"));
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key >= "1" && e.key <= "8") {
        e.preventDefault();
        const views = Object.keys(VIEW_TITLES);
        setView(views[Number(e.key) - 1]);
        return;
      }
      if (e.key === "Escape") {
        closePalette();
        closeContextMenu();
      }
    });
  }

  // ---------- Wire All Interactions ----------
  function initUI() {
    initNativeChrome();

    if (window.XWSpace && window.XWSpace.motionToggle) {
      const mt = document.getElementById("motion-toggle");
      if (mt) window.XWSpace.motionToggle(mt);
    }

    document.querySelectorAll("[data-nav]").forEach((el) => {
      el.addEventListener("click", () => setView(el.dataset.nav));
    });

    document.getElementById("btn-command-palette").addEventListener("click", openPalette);
    document.getElementById("cmd-palette").addEventListener("click", (e) => {
      if (e.target.id === "cmd-palette") closePalette();
    });
    const palInp = document.getElementById("cmd-palette-input");
    palInp.addEventListener("input", () => { paletteIndex = 0; renderPaletteList(palInp.value); });
    palInp.addEventListener("keydown", (e) => {
      const list = document.getElementById("cmd-palette-list");
      const matches = list._matches || [];
      if (e.key === "ArrowDown") { e.preventDefault(); paletteIndex = (paletteIndex + 1) % Math.max(1, matches.length); renderPaletteList(palInp.value); }
      else if (e.key === "ArrowUp") { e.preventDefault(); paletteIndex = (paletteIndex - 1 + Math.max(1, matches.length)) % Math.max(1, matches.length); renderPaletteList(palInp.value); }
      else if (e.key === "Enter" && matches[paletteIndex]) { e.preventDefault(); const cmd = matches[paletteIndex]; closePalette(); cmd.run(); }
    });

    // Context menu actions
    document.getElementById("ctx-menu").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-ctx]");
      if (!btn || !ctxRowItem) return;
      const item = ctxRowItem;
      closeContextMenu();
      if (btn.dataset.ctx === "copy") copyText(item.final_text);
      else if (btn.dataset.ctx === "copy-raw") copyText(item.raw_text || item.final_text);
      else if (btn.dataset.ctx === "inspect") {
        selectedHistoryId = item.id;
        setView("history");
      } else if (btn.dataset.ctx === "delete") {
        await apiPost("/api/history/delete", { id: item.id });
        showToast("Deleted dictation.");
        if (activeView === "overview") refreshOverview();
        if (activeView === "history") refreshHistory();
      }
    });

    document.getElementById("btn-dictate").addEventListener("click", () => apiPost("/api/actions/dictate/toggle"));

    const micBtn = document.getElementById("btn-mic-test");
    async function setMicTest(active) {
      const res = await apiPost("/api/actions/mic-test", { active });
      micBtn.setAttribute("aria-pressed", String(active));
      micBtn.textContent = active ? "Stop test" : "Test mic";
      const mtBanner = document.getElementById("mictest-banner");
      if (mtBanner) mtBanner.hidden = !active;
      if (res.active_mic && res.active_mic.name) {
        document.getElementById("mictest-device-name").textContent = res.active_mic.name;
      }
      isCapturingAudio = active || !!(state && state.recording);
      if (!active) {
        targetBars = new Array(18).fill(0.06);
        liveLevel = 0;
        document.getElementById("deck-signal-level").textContent = "Signal: idle";
        document.getElementById("mictest-meter-fill").style.transform = "scaleX(0)";
        document.getElementById("mictest-level").textContent = "0%";
        document.getElementById("mictest-hint").textContent = "Speak to test or switch mic in the top bar";
      }
    }
    micBtn.addEventListener("click", () => setMicTest(micBtn.getAttribute("aria-pressed") !== "true"));
    document.getElementById("btn-mictest-stop").addEventListener("click", () => setMicTest(false));

    document.getElementById("btn-quick-engine").addEventListener("click", async () => {
      const nxt = state?.engine === "parakeet" ? "whisper" : "parakeet";
      await savePartialSettings({ stt_engine: nxt });
      showToast(`Switching to ${nxt}...`);
    });

    document.getElementById("theme-toggle").addEventListener("click", async () => {
      const cur = document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
      const nxt = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", nxt);
      sendNative(`theme:${nxt}`);
      await savePartialSettings({ theme: nxt });
    });

    let lastDeviceRefreshAt = 0;
    async function refreshDevicesIfIdle() {
      const now = Date.now();
      if (now - lastDeviceRefreshAt < 3000) return;
      if (state && (state.recording || state.meeting_recording)) return;
      lastDeviceRefreshAt = now;
      try {
        const res = await apiPost("/api/devices/refresh", {});
        if (res && res.ok && state) {
          state.devices = res.devices || state.devices;
          state.active_mic = res.active_mic || state.active_mic;
          renderState(state);
        }
      } catch {}
    }

    const topMicSel = document.getElementById("top-mic-select");
    topMicSel.addEventListener("pointerdown", () => { refreshDevicesIfIdle(); });
    topMicSel.addEventListener("change", async (e) => {
      const raw = e.target.value;
      const micDev = raw === "" ? null : raw;
      await savePartialSettings({ mic_device: micDev });
      const fresh = await apiGet("/api/state");
      renderState(fresh);
      const name = (fresh.active_mic && fresh.active_mic.name) || "Selected microphone";
      const api = (fresh.active_mic && fresh.active_mic.api) ? ` (${fresh.active_mic.api})` : "";
      showToast(`Active microphone: ${name}${api}`);
    });
    const setMicSel = document.getElementById("set-mic");
    if (setMicSel) setMicSel.addEventListener("pointerdown", () => { refreshDevicesIfIdle(); });

    // History filters
    let searchTimer = null;
    document.getElementById("history-search").addEventListener("input", (e) => {
      historyFilter.search = e.target.value.trim();
      clearTimeout(searchTimer);
      searchTimer = setTimeout(refreshHistory, 160);
    });
    document.querySelectorAll("[data-lang-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        historyFilter.language = btn.dataset.langFilter;
        document.querySelectorAll("[data-lang-filter]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
        refreshHistory();
      });
    });
    document.getElementById("btn-clear-history").addEventListener("click", async () => {
      if (!window.confirm("Clear all saved dictations from local history?")) return;
      await apiPost("/api/history/clear");
      showToast("History cleared.");
      refreshHistory();
    });

    // Dictionary forms
    document.getElementById("form-add-words").addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = document.getElementById("dict-words-input");
      if (!inp.value.trim()) return;
      const res = await apiPost("/api/dictionary/add", { words: inp.value });
      inp.value = "";
      showToast(`Added ${(res.added || []).length} word(s).`);
      refreshDictionary();
    });
    document.getElementById("form-add-correction").addEventListener("submit", async (e) => {
      e.preventDefault();
      const h = document.getElementById("corr-heard");
      const w = document.getElementById("corr-word");
      await apiPost("/api/dictionary/correction/add", { heard: h.value, word: w.value });
      h.value = ""; w.value = "";
      showToast("Correction rule saved.");
      refreshDictionary();
    });

    // Snippets & Styles
    document.getElementById("form-snippet").addEventListener("submit", async (e) => {
      e.preventDefault();
      await apiPost("/api/snippets/save", {
        trigger: document.getElementById("snip-trigger").value,
        expansion: document.getElementById("snip-expansion").value,
        match_mode: document.getElementById("snip-mode").value,
        category: document.getElementById("snip-category").value,
      });
      e.target.reset();
      document.getElementById("snip-category").value = "General";
      showToast("Snippet saved.");
      refreshSnippets();
    });
    document.getElementById("form-style").addEventListener("submit", async (e) => {
      e.preventDefault();
      await apiPost("/api/styles/save", {
        name: document.getElementById("style-name").value,
        match_pattern: document.getElementById("style-match").value,
        style: document.getElementById("style-mode").value,
        prompt_note: document.getElementById("style-note").value,
      });
      e.target.reset();
      showToast("App style saved.");
      refreshStyles();
    });

    // Meetings controls
    document.getElementById("btn-meeting-toggle").addEventListener("click", () => apiPost("/api/meetings/toggle"));
    document.getElementById("btn-open-meetings").addEventListener("click", () => apiPost("/api/meetings/open-folder"));
    document.getElementById("btn-enroll").addEventListener("click", async () => {
      await apiPost("/api/meetings/enroll", { seconds: 18 });
      showToast("Speak normally for 18 seconds to enroll your voice.");
    });
    document.getElementById("btn-pick-audio").addEventListener("click", async () => {
      if (hasWebView2()) {
        sendNative("pick-audio");
        return;
      }
      if (hasPyWebView() && window.pywebview.api.pick_audio_file) {
        const path = await window.pywebview.api.pick_audio_file();
        if (path) {
          await apiPost("/api/meetings/transcribe-file", { path });
          showToast("Queued audio file for transcription.");
          refreshMeetings();
        }
        return;
      }
      const p = window.prompt("Enter the full path to a WAV, MP3, or M4A recording:");
      if (p) {
        await apiPost("/api/meetings/transcribe-file", { path: p });
        showToast("Queued audio file for transcription.");
        refreshMeetings();
      }
    });
    document.getElementById("btn-rename-speaker").addEventListener("click", async () => {
      const oldName = document.getElementById("rename-old").value;
      const newName = document.getElementById("rename-new").value.trim();
      if (!activeMeetingFile || !oldName || !newName) return;
      await apiPost("/api/meetings/rename-speaker", { filename: activeMeetingFile, old_name: oldName, new_name: newName });
      document.getElementById("rename-new").value = "";
      showToast(`Renamed ${oldName} to ${newName}.`);
      openMeeting(activeMeetingFile);
    });

    // Playground
    document.querySelectorAll("[data-sample]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const s = SAMPLES[btn.dataset.sample];
        if (!s) return;
        document.getElementById("pg-input").value = s.text;
        document.getElementById("pg-lang").value = s.lang;
      });
    });
    document.getElementById("btn-run-pg").addEventListener("click", async () => {
      const text = document.getElementById("pg-input").value.trim();
      if (!text) return;
      const out = document.getElementById("pg-output");
      out.hidden = false;
      out.textContent = "Running local pipeline...";
      const res = await apiPost("/api/playground", {
        text,
        language: document.getElementById("pg-lang").value,
        style: document.getElementById("pg-style").value,
      });
      const note = res.snippet_trigger ? `Snippet (${res.snippet_trigger})` : (res.used_llm ? "Local LLM" : "Fast-path");
      out.textContent = `${res.final_text}\n\n[${note} · ${res.elapsed_ms} ms]`;
    });

    // Settings sub-tabs & auto-save bindings
    document.querySelectorAll(".sv-subtab").forEach((tab) => {
      tab.addEventListener("click", () => switchSettingsTab(tab.dataset.stab));
    });
    document.querySelectorAll("[data-record-target]").forEach(wireKeyRecorder);

    document.getElementById("form-custom-hotkey").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiPost("/api/hotkeys/save", {
          name: document.getElementById("chk-name").value.trim(),
          hotkey: document.getElementById("chk-key").value.trim(),
          action: document.getElementById("chk-action").value,
          param: document.getElementById("chk-param").value.trim(),
        });
        document.getElementById("chk-name").value = "";
        document.getElementById("chk-key").value = "";
        document.getElementById("chk-param").value = "";
        showToast("Custom hotkey active.");
        renderState(await apiGet("/api/state"));
      } catch (err) {
        showToast(err.message);
      }
    });

    // Wire instant auto-save across all Settings inputs & switches
    const autoBind = [
      ["set-hotkey", () => ({ hotkey: document.getElementById("set-hotkey").value.trim() || "<" })],
      ["set-hotkey-mode", () => ({ hotkey_mode: document.getElementById("set-hotkey-mode").value })],
      ["set-command-hotkey", () => ({ command_hotkey: document.getElementById("set-command-hotkey").value.trim() || "CTRL+ALT+E" })],
      ["set-learn-hotkey", () => ({ learn_hotkey: document.getElementById("set-learn-hotkey").value.trim() || "CTRL+ALT+L" })],
      ["set-mic", () => {
        const v = document.getElementById("set-mic").value;
        return { mic_device: v === "" ? null : v };
      }],
      ["set-silence", () => ({ auto_stop_silence_seconds: Number(document.getElementById("set-silence").value) || 0 })],
      ["set-instant-mic", () => ({ instant_mic: document.getElementById("set-instant-mic").checked })],
      ["set-sound-cues", () => ({ sound_cues: document.getElementById("set-sound-cues").checked })],
      ["set-hud-pos", () => ({ hud_position: document.getElementById("set-hud-pos").value })],
      ["set-paste-mode", () => ({ paste_mode: document.getElementById("set-paste-mode").value })],
      ["set-hud-enabled", () => ({ hud_enabled: document.getElementById("set-hud-enabled").checked })],
      ["set-hud-idle", () => ({ hud_idle_bar: document.getElementById("set-hud-idle").checked })],
      ["set-restore-clip", () => ({ restore_clipboard: document.getElementById("set-restore-clip").checked })],
      ["set-autostart", () => ({ launch_at_login: document.getElementById("set-autostart").checked })],
      ["set-ai-mode", () => {
        const mode = document.getElementById("set-ai-mode").value;
        syncAiModeBoxes(mode);
        const label = mode === "cloud" ? "Cloud AI opt-in" : (mode === "local" ? "Local offline AI" : "AI cleanup off");
        showToast(`Switched to ${label}.`);
        return { ai_mode: mode };
      }],
      ["set-local-model", () => {
        showToast("Switching local AI model...");
        return { local_model: document.getElementById("set-local-model").value };
      }],
      ["set-cloud-provider", () => {
        const prov = document.getElementById("set-cloud-provider").value;
        const meta = getProviderMeta(prov);
        const savedMap = (state && state.config && state.config.cloud_provider_models) || {};
        const nextModel = savedMap[prov] || meta.default_model || "";
        syncCloudProviderUI(prov, [], nextModel);
        const out = document.getElementById("cloud-test-output");
        if (out) out.textContent = `Switched to ${meta.name}. Store your API key in Windows Credential Vault or click Test & load models.`;
        showToast(`Cloud provider: ${meta.name}`);
        return { cloud_provider: prov, cloud_model: nextModel };
      }],
      ["set-cloud-model", () => {
        const prov = document.getElementById("set-cloud-provider").value;
        const model = document.getElementById("set-cloud-model").value;
        showToast(`Updated cloud model to ${model}.`);
        return { cloud_provider: prov, cloud_model: model };
      }],
      ["set-cloud-base-url", () => {
        const url = document.getElementById("set-cloud-base-url").value.trim();
        showToast("Saved custom endpoint URL.");
        return { cloud_provider: "custom", cloud_custom_base_url: url };
      }],
      ["set-cloud-custom-model", () => {
        const model = document.getElementById("set-cloud-custom-model").value.trim();
        showToast("Saved custom model ID.");
        return { cloud_provider: "custom", cloud_model: model };
      }],
      ["set-meeting-cloud-ai", () => {
        const on = document.getElementById("set-meeting-cloud-ai").checked;
        showToast(on ? "Meetings will use your Cloud AI provider." : "Meetings locked to 100% local AI.");
        return { meeting_cloud_ai: on };
      }],
      ["set-live-transcription", () => ({ live_transcription: document.getElementById("set-live-transcription").checked })],
      ["set-language", () => ({ language: document.getElementById("set-language").value || null })],
      ["set-default-style", () => {
        const st = document.getElementById("set-default-style").value;
        const mode = document.getElementById("set-ai-mode").value;
        syncStandardFormattingBox(mode, st);
        return { default_style: st };
      }],
      ["set-fmt-greetings", () => ({ format_greeting_breaks: document.getElementById("set-fmt-greetings").checked })],
      ["set-fmt-paragraphs", () => ({ format_auto_paragraphs: document.getElementById("set-fmt-paragraphs").checked })],
      ["set-fmt-signoffs", () => ({ format_signoff_breaks: document.getElementById("set-fmt-signoffs").checked })],
      ["set-default-style-note", () => ({ default_style_note: document.getElementById("set-default-style-note").value.trim() })],
      ["set-pk-threads", () => ({ parakeet_threads: Math.max(1, Number(document.getElementById("set-pk-threads").value) || 6) })],
      ["set-llm-threads", () => ({ llm_threads: Math.max(1, Number(document.getElementById("set-llm-threads").value) || 6) })],
      ["set-fastpath", () => ({ llm_fast_path: document.getElementById("set-fastpath").checked })],
      ["set-app-styles", () => ({ app_styles_enabled: document.getElementById("set-app-styles").checked })],
      ["set-snippets", () => ({ snippets_enabled: document.getElementById("set-snippets").checked })],
    ];
    autoBind.forEach(([id, getter]) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener("change", () => savePartialSettings(getter()));
    });

    // Multi-provider credential management (DPAPI-encrypted Windows Credential Manager vault)
    document.getElementById("btn-save-cloud-key").addEventListener("click", async () => {
      const prov = document.getElementById("set-cloud-provider").value;
      const meta = getProviderMeta(prov);
      const inp = document.getElementById("set-cloud-key");
      const val = inp.value.trim();
      if (!val) { showToast(`Paste a ${meta.short_name} API key first.`); return; }
      try {
        const res = await apiPost("/api/ai/cloud-key", { provider: prov, api_key: val });
        inp.value = "";
        showToast(res.key_set ? `Encrypted & stored (${meta.vault_target}).` : "Could not store key.");
        renderState(await apiGet("/api/state"));
        document.getElementById("btn-test-cloud").click();
      } catch (err) {
        showToast(err.message);
      }
    });
    document.getElementById("btn-clear-cloud-key").addEventListener("click", async () => {
      const prov = document.getElementById("set-cloud-provider").value;
      const meta = getProviderMeta(prov);
      await apiPost("/api/ai/cloud-key", { provider: prov, clear: true });
      showToast(`Removed ${meta.short_name} key from Windows Credential Manager.`);
      renderState(await apiGet("/api/state"));
    });
    document.getElementById("btn-test-cloud").addEventListener("click", async () => {
      const prov = document.getElementById("set-cloud-provider").value;
      const meta = getProviderMeta(prov);
      const out = document.getElementById("cloud-test-output");
      out.textContent = `Testing ${meta.name} connection and loading models...`;
      try {
        if (prov === "custom") {
          const url = document.getElementById("set-cloud-base-url").value.trim();
          const cm = document.getElementById("set-cloud-custom-model").value.trim();
          await apiPost("/api/settings", { cloud_provider: "custom", cloud_custom_base_url: url, cloud_model: cm });
        }
        const res = await apiPost("/api/ai/test-cloud", { provider: prov });
        out.textContent = res.message || (res.ok ? "Connected." : "Failed.");
        if (res.models && res.models.length) {
          syncCloudProviderUI(prov, res.models, res.model || meta.default_model);
        }
        renderState(await apiGet("/api/state"));
        showToast(res.ok ? `Connected: ${meta.short_name} / ${res.model} (${res.elapsed_ms} ms)` : `${meta.short_name} test failed.`);
      } catch (err) {
        out.textContent = err.message;
      }
    });
  }

  async function boot() {
    initUI();
    initObservatoryGraphics();
    connectEvents();
    try {
      const [s, dict] = await Promise.all([apiGet("/api/state"), apiGet("/api/dictionary")]);
      renderState(s);
      document.getElementById("nav-dict-count").textContent = (dict.words || []).length;
      await refreshOverview();
    } catch (e) {
      showToast(`Could not reach Speak service: ${e.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
