/* Speak V2 SatelliteConstellation: 3D-projected spacecraft orbiting a single NASA planetary body.
   Replaces pie-chart discs with distinct vector satellites (solar arrays, MLI bus, parabolic dishes,
   transponder LEDs, tapering orbital wake arcs, planet occlusion, and CAD hover lock-on reticles). */
(function () {
  "use strict";

  const ORBIT_BODIES = [
    { src: "xwspace/assets/Photos/moon-disc.jpg", credit: "Planet body: NASA, Apollo 11", tint: "rgba(140, 195, 217, 0.16)" },
    { src: "xwspace/assets/Photos/mars-disc.jpg", credit: "Planet body: NASA/JPL/USGS, Viking", tint: "rgba(224, 160, 122, 0.16)" },
  ];

  // Staggered inclined orbital elements for 4 distinct language craft
  const ORBIT_SLOTS = [
    { key: "en", code: "SAT-01", name: "English", role: "Comms Relay", archetype: "relay", colorVar: "--data-1", fallback: "#349dd0", tilt: -0.32, squash: 0.37, rMult: 1.62, phase0: 0.45 },
    { key: "da", code: "SAT-02", name: "Danish", role: "Polar Telemetry", archetype: "polar", colorVar: "--data-2", fallback: "#c67447", tilt: 0.20, squash: 0.41, rMult: 1.96, phase0: 2.35 },
    { key: "de", code: "SAT-03", name: "German", role: "Dual-Boom Array", archetype: "boom", colorVar: "--data-3", fallback: "#5d85ce", tilt: -0.14, squash: 0.44, rMult: 2.30, phase0: 4.10 },
    { key: "fr", code: "SAT-04", name: "French", role: "3U CubeSat", archetype: "cubesat", colorVar: "--data-4", fallback: "#b0922e", tilt: 0.34, squash: 0.38, rMult: 2.64, phase0: 5.55 },
  ];

  function createSatelliteConstellation(canvas, opts) {
    opts = opts || {};
    const XW = window.XWSpace;
    if (!XW || !XW.canvasLoop || !canvas) {
      return { update: () => {}, ping: () => {}, destroy: () => {} };
    }

    const host = opts.host || canvas.parentElement;
    const chosenBody = ORBIT_BODIES[Math.floor(Math.random() * ORBIT_BODIES.length)];
    const bodyImg = new Image();
    let loop = null;
    bodyImg.onload = () => { if (loop) loop.redraw(); };
    bodyImg.src = chosenBody.src;
    if (opts.creditEl) opts.creditEl.textContent = chosenBody.credit;

    let metricsByLang = {};
    let fastPathPct = 75;
    let pingLang = "";
    let pingUntil = 0;

    let cx = 0, cy = 0, R = 64, maxRx = 220;
    let hovered = null;
    let focused = null;
    let craftStates = [];

    function readTokens() {
      const cs = getComputedStyle(canvas);
      const get = (k, fb) => cs.getPropertyValue(k).trim() || fb;
      return {
        copper: get("--palette-copper", "#e0a07a"),
        copperDeep: get("--palette-copper-deep", "#c67447"),
        lunar: get("--palette-lunar", "#d3d9d4"),
        slate: get("--palette-slate", "#2e3944"),
        tealDeep: get("--palette-teal-deep", "#0e3b4e"),
        line: get("--canvas-line", "#3a4752"),
        text: get("--canvas-text", "#eef1ee"),
        muted: get("--text-muted", "#9aafb3"),
        bg: get("--canvas-surface", "#161c21"),
        series: ORBIT_SLOTS.map((s) => get(s.colorVar, s.fallback)),
      };
    }

    function layout(frame) {
      const w = frame.w;
      const h = frame.h;
      cx = w * 0.54;
      cy = h * 0.47;
      R = Math.max(40, Math.min(w * 0.145, h * 0.235));
      maxRx = Math.min(w * 0.44, h * 0.46);
    }

    function orbitPoint(rx, squash, tilt, theta, enter) {
      const eRx = rx * enter;
      const ex = Math.cos(theta) * eRx;
      const ey = Math.sin(theta) * eRx * squash;
      const c = Math.cos(tilt);
      const s = Math.sin(tilt);
      return {
        x: cx + ex * c - ey * s,
        y: cy + ex * s + ey * c,
        z: Math.sin(theta),
      };
    }

    function computeStates(frame) {
      const tokens = readTokens();
      const wordsList = ORBIT_SLOTS.map((slot) => (metricsByLang[slot.key]?.words || 0));
      const maxWords = Math.max(10, ...wordsList);
      const minRx = R * 1.48;
      const span = Math.max(48, maxRx - minRx);

      craftStates = ORBIT_SLOTS.map((slot, idx) => {
        const m = metricsByLang[slot.key] || { words: 0, count: 0, median_ms: 0 };
        const rx = minRx + span * (idx / Math.max(1, ORBIT_SLOTS.length - 1));
        const omega = 0.24 * Math.pow(minRx / rx, 1.25);
        const theta = slot.phase0 + frame.t * omega;
        const pos = orbitPoint(rx, slot.squash, slot.tilt, theta, frame.enter);
        const persp = 0.78 + 0.40 * ((pos.z + 1) * 0.5);
        const volFactor = 0.88 + 0.34 * Math.sqrt((m.words || 0) / maxWords);
        const scale = persp * volFactor;
        const alpha = pos.z < 0 ? 0.58 + 0.34 * (1 + pos.z) : 1.0;
        const nadirAngle = Math.atan2(cy - pos.y, cx - pos.x);
        return {
          slot,
          idx,
          color: tokens.series[idx],
          words: m.words || 0,
          count: m.count || 0,
          medianMs: m.median_ms || 0,
          rx,
          theta,
          x: pos.x,
          y: pos.y,
          z: pos.z,
          scale,
          alpha,
          nadirAngle,
        };
      });
    }

    function drawOrbitTrack(ctx, st, tokens, isActive) {
      const eRx = Math.max(1, st.rx * (loop ? loop.frame.enter : 1));
      ctx.save();
      ctx.strokeStyle = isActive ? st.color : tokens.line;
      ctx.lineWidth = isActive ? 1.5 : 1;
      ctx.globalAlpha = isActive ? 0.78 : 0.28;
      if (!isActive) ctx.setLineDash([3, 6]);
      ctx.beginPath();
      ctx.ellipse(cx, cy, eRx, Math.max(1, eRx * st.slot.squash), st.slot.tilt, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    function drawWakeTrail(ctx, st, enter) {
      const segs = 16;
      const arcLen = 0.48;
      ctx.save();
      ctx.lineCap = "round";
      let prev = { x: st.x, y: st.y };
      for (let i = 1; i <= segs; i++) {
        const frac = i / segs;
        const p = orbitPoint(st.rx, st.slot.squash, st.slot.tilt, st.theta - frac * arcLen, enter);
        ctx.strokeStyle = st.color;
        ctx.globalAlpha = (1 - frac) * 0.45 * st.alpha;
        ctx.lineWidth = Math.max(0.5, (1 - frac) * 2.1 * st.scale);
        ctx.beginPath();
        ctx.moveTo(prev.x, prev.y);
        ctx.lineTo(p.x, p.y);
        ctx.stroke();
        prev = p;
      }
      ctx.restore();
    }

    function drawSolarWing(ctx, x, y, w, h, tokens, accent, cells) {
      ctx.save();
      ctx.fillStyle = tokens.tealDeep;
      ctx.strokeStyle = accent;
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      ctx.rect(x, y, w, h);
      ctx.fill();
      ctx.stroke();
      // Photovoltaic grid lines
      ctx.strokeStyle = "rgba(211, 217, 212, 0.34)";
      ctx.lineWidth = 0.6;
      ctx.beginPath();
      for (let i = 1; i < cells; i++) {
        const gx = x + (w * i) / cells;
        ctx.moveTo(gx, y);
        ctx.lineTo(gx, y + h);
      }
      ctx.moveTo(x, y + h * 0.5);
      ctx.lineTo(x + w, y + h * 0.5);
      ctx.stroke();
      ctx.restore();
    }

    function drawSpacecraft(ctx, st, tokens, tNow) {
      const s = st.scale;
      const isPing = pingLang === st.slot.key && performance.now() < pingUntil;
      const pulse = 0.35 + 0.65 * Math.pow(0.5 + 0.5 * Math.sin(tNow * (isPing ? 14 : 3.2) + st.idx * 1.7), 4);

      ctx.save();
      ctx.globalAlpha = st.alpha;
      ctx.translate(st.x, st.y);
      // Orient +Y toward the NASA planet (nadir)
      ctx.rotate(st.nadirAngle - Math.PI / 2);
      ctx.scale(s, s);

      const arch = st.slot.archetype;

      if (arch === "relay") {
        // SAT-01: Comms Relay with twin extended solar wings + octagonal copper MLI bus + parabolic nadir dish
        ctx.strokeStyle = tokens.lunar;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(-22, 0);
        ctx.lineTo(22, 0);
        ctx.stroke();
        drawSolarWing(ctx, -23, -3.8, 16.5, 7.6, tokens, st.color, 5);
        drawSolarWing(ctx, 6.5, -3.8, 16.5, 7.6, tokens, st.color, 5);

        // Octagonal copper foil bus
        ctx.fillStyle = tokens.copperDeep;
        ctx.strokeStyle = tokens.copper;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(-3.2, -5); ctx.lineTo(3.2, -5);
        ctx.lineTo(5.2, -2); ctx.lineTo(5.2, 2.5);
        ctx.lineTo(3.2, 5); ctx.lineTo(-3.2, 5);
        ctx.lineTo(-5.2, 2.5); ctx.lineTo(-5.2, -2);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();

        // Parabolic high-gain dish facing nadir (+Y)
        ctx.strokeStyle = tokens.lunar;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.arc(0, 6.2, 4.8, Math.PI * 1.15, Math.PI * 1.85);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(0, 5); ctx.lineTo(0, 9.6);
        ctx.stroke();
      } else if (arch === "polar") {
        // SAT-02: Polar Telemetry Craft with lunar-silver hexagonal bus + angled paddles + nadir optical scan cone
        ctx.fillStyle = "rgba(198, 116, 71, 0.14)";
        ctx.beginPath();
        ctx.moveTo(0, 5);
        ctx.lineTo(-7, 17);
        ctx.lineTo(7, 17);
        ctx.closePath();
        ctx.fill();

        const tiltW = 13.5 * (0.72 + 0.28 * Math.abs(Math.cos(st.theta * 0.5 + st.idx)));
        ctx.strokeStyle = tokens.lunar;
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(-tiltW - 5, -1); ctx.lineTo(tiltW + 5, -1);
        ctx.stroke();
        drawSolarWing(ctx, -tiltW - 5.5, -4.6, tiltW, 6.8, tokens, st.color, 4);
        drawSolarWing(ctx, 5.5, -4.6, tiltW, 6.8, tokens, st.color, 4);

        // Silver-lunar hexagonal core
        ctx.fillStyle = tokens.slate;
        ctx.strokeStyle = tokens.lunar;
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(-4, -5.2); ctx.lineTo(4, -5.2);
        ctx.lineTo(5.6, 0); ctx.lineTo(3.6, 5.2);
        ctx.lineTo(-3.6, 5.2); ctx.lineTo(-5.6, 0);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();

        // Nadir optical lens
        ctx.fillStyle = st.color;
        ctx.beginPath();
        ctx.arc(0, 5.2, 2.0, 0, Math.PI * 2);
        ctx.fill();
      } else if (arch === "boom") {
        // SAT-03: Deep-Space Dual-Boom with swept wings + copper radiator + twin aft whips
        ctx.strokeStyle = tokens.lunar;
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.moveTo(-2.5, -5); ctx.lineTo(-5.5, -12.5);
        ctx.moveTo(2.5, -5); ctx.lineTo(5.5, -12.5);
        ctx.stroke();

        drawSolarWing(ctx, -20.5, -2.5, 14.5, 6.4, tokens, st.color, 4);
        drawSolarWing(ctx, 6.0, -2.5, 14.5, 6.4, tokens, st.color, 4);

        // Cylindrical truss bus + copper louvers
        ctx.fillStyle = tokens.slate;
        ctx.strokeStyle = tokens.lunar;
        ctx.lineWidth = 1;
        ctx.fillRect(-4.2, -5.2, 8.4, 10.6);
        ctx.strokeRect(-4.2, -5.2, 8.4, 10.6);
        ctx.fillStyle = tokens.copper;
        ctx.fillRect(-2.4, -2.4, 4.8, 1.4);
        ctx.fillRect(-2.4, 0.8, 4.8, 1.4);
      } else {
        // SAT-04: 3U CubeSat Array with 4 deployed X-wing micro-panels + forward helical spire
        ctx.save();
        [0.48, -0.48].forEach((ang) => {
          ctx.save();
          ctx.rotate(ang);
          drawSolarWing(ctx, -16.5, -2.2, 11.5, 4.4, tokens, st.color, 3);
          drawSolarWing(ctx, 5.0, -2.2, 11.5, 4.4, tokens, st.color, 3);
          ctx.restore();
        });
        ctx.restore();

        // 3U rectangular bus
        ctx.fillStyle = tokens.slate;
        ctx.strokeStyle = tokens.lunar;
        ctx.lineWidth = 1;
        ctx.fillRect(-3.6, -4.8, 7.2, 9.6);
        ctx.strokeRect(-3.6, -4.8, 7.2, 9.6);
        ctx.fillStyle = tokens.copper;
        ctx.fillRect(-3.6, 2.2, 7.2, 2.6);

        // Forward helical spire
        ctx.strokeStyle = st.color;
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(0, 4.8); ctx.lineTo(0, 10.5);
        ctx.stroke();
      }

      // Telemetry transponder LED beacon at core
      const ledCol = isPing ? tokens.copper : st.color;
      ctx.fillStyle = ledCol;
      ctx.globalAlpha = st.alpha * pulse;
      ctx.beginPath();
      ctx.arc(0, -0.5, isPing ? 3.2 : 2.1, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = tokens.text;
      ctx.globalAlpha = st.alpha * Math.min(1, pulse + 0.25);
      ctx.beginPath();
      ctx.arc(0, -0.5, 0.95, 0, Math.PI * 2);
      ctx.fill();

      ctx.restore();
    }

    function drawPlanet(ctx, tokens) {
      // Subtle atmospheric halo behind the single NASA planetary disc
      const halo = ctx.createRadialGradient(cx, cy, R * 0.85, cx, cy, R * 1.45);
      halo.addColorStop(0, chosenBody.tint);
      halo.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.45, 0, Math.PI * 2);
      ctx.fill();

      // Clipped NASA planetary disc
      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.clip();
      if (bodyImg.complete && bodyImg.naturalWidth) {
        ctx.drawImage(bodyImg, cx - R, cy - R, R * 2, R * 2);
      } else {
        ctx.fillStyle = tokens.slate;
        ctx.fillRect(cx - R, cy - R, R * 2, R * 2);
      }
      // Realistic solar terminator shading (sunlit top-left, shadowed bottom-right limb)
      const term = ctx.createRadialGradient(cx - R * 0.36, cy - R * 0.34, R * 0.12, cx + R * 0.18, cy + R * 0.18, R * 1.25);
      term.addColorStop(0, "rgba(255, 255, 255, 0.06)");
      term.addColorStop(0.55, "rgba(10, 14, 18, 0.08)");
      term.addColorStop(1, "rgba(8, 12, 16, 0.68)");
      ctx.fillStyle = term;
      ctx.fillRect(cx - R, cy - R, R * 2, R * 2);
      ctx.restore();

      // Crisp 1px orbital horizon rim
      ctx.strokeStyle = "rgba(211, 217, 212, 0.24)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.stroke();
    }

    function drawCallouts(ctx, frame, tokens, activeCraft) {
      if (frame.enter < 0.92) return;
      const placedBoxes = [];
      // Reserve bottom-left safe area where mic dropdown sits
      const safeBottomY = frame.h - 68;
      const safeTopY = 46;

      ctx.save();
      ctx.font = '500 11px "IBM Plex Mono", Consolas, monospace';

      craftStates.forEach((st) => {
        if (st === activeCraft) return;
        const dist = Math.hypot(st.x - cx, st.y - cy);
        if (dist < R + 16) return;

        const dirX = st.x >= cx ? 1 : -1;
        const dirY = st.y >= cy ? 1 : -1;
        const text = `${st.slot.key.toUpperCase()} ${st.words}w`;
        const tw = ctx.measureText(text).width;
        const padX = 6;
        const boxW = tw + padX * 2;
        const boxH = 18;

        let lx = st.x + dirX * (18 * st.scale + 8);
        let ly = st.y + dirY * 12;
        if (dirX < 0) lx -= boxW;
        lx = Math.max(12, Math.min(frame.w - boxW - 12, lx));
        ly = Math.max(safeTopY, Math.min(safeBottomY - boxH, ly));

        // De-conflict overlapping callout boxes
        for (let tries = 0; tries < 4; tries++) {
          const hit = placedBoxes.some((b) => !(lx + boxW + 4 < b.x || lx > b.x + b.w + 4 || ly + boxH + 3 < b.y || ly > b.y + b.h + 3));
          if (!hit) break;
          ly = Math.max(safeTopY, Math.min(safeBottomY - boxH, ly + (dirY >= 0 ? 20 : -20)));
        }
        placedBoxes.push({ x: lx, y: ly, w: boxW, h: boxH });

        // Fine elbow leader line
        ctx.strokeStyle = st.color;
        ctx.globalAlpha = 0.55 * st.alpha;
        ctx.lineWidth = 1;
        const anchorX = dirX > 0 ? lx : lx + boxW;
        const anchorY = ly + boxH * 0.5;
        ctx.beginPath();
        ctx.moveTo(st.x + dirX * 10 * st.scale, st.y);
        ctx.lineTo(anchorX, anchorY);
        ctx.stroke();

        // Minimal telemetry label pill
        ctx.globalAlpha = 0.88 * st.alpha;
        ctx.fillStyle = tokens.bg;
        ctx.fillRect(lx, ly, boxW, boxH);
        ctx.strokeStyle = tokens.line;
        ctx.strokeRect(lx + 0.5, ly + 0.5, boxW - 1, boxH - 1);
        ctx.fillStyle = tokens.text;
        ctx.textAlign = "left";
        ctx.textBaseline = "middle";
        ctx.fillText(text, lx + padX, ly + boxH * 0.5 + 0.5);
      });
      ctx.restore();
    }

    function drawLockOnReticle(ctx, st, frame, tokens) {
      ctx.save();
      // Dashed nadir telemetry downlink to planet
      ctx.strokeStyle = tokens.copper;
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 4]);
      ctx.globalAlpha = 0.75;
      ctx.beginPath();
      ctx.moveTo(st.x, st.y);
      ctx.lineTo(cx, cy);
      ctx.stroke();
      ctx.setLineDash([]);

      // 4-corner CAD target brackets around craft
      const b = Math.round(24 * st.scale);
      const arm = 6;
      ctx.strokeStyle = tokens.copper;
      ctx.lineWidth = 1.5;
      ctx.globalAlpha = 0.95;
      [[-1, -1], [1, -1], [-1, 1], [1, 1]].forEach(([sx, sy]) => {
        const x0 = st.x + sx * b;
        const y0 = st.y + sy * b;
        ctx.beginPath();
        ctx.moveTo(x0, y0 - sy * arm);
        ctx.lineTo(x0, y0);
        ctx.lineTo(x0 - sx * arm, y0);
        ctx.stroke();
      });

      // Monospace telemetry HUD card
      const title = `${st.slot.code} // ${st.slot.name.toUpperCase()}`;
      const sub = `${st.words.toLocaleString()} words · ${st.count} runs · ${Math.round(fastPathPct)}% fast-path`;
      ctx.font = '500 11px "IBM Plex Mono", Consolas, monospace';
      const w1 = ctx.measureText(title).width;
      const w2 = ctx.measureText(sub).width;
      const cw = Math.max(w1, w2) + 20;
      const ch = 44;
      let tx = st.x + (st.x > frame.w * 0.58 ? -(cw + b + 10) : b + 10);
      let ty = st.y - ch * 0.5;
      tx = Math.max(12, Math.min(frame.w - cw - 12, tx));
      ty = Math.max(46, Math.min(frame.h - ch - 68, ty));

      ctx.fillStyle = tokens.bg;
      ctx.globalAlpha = 0.96;
      ctx.fillRect(tx, ty, cw, ch);
      ctx.strokeStyle = tokens.copper;
      ctx.lineWidth = 1;
      ctx.strokeRect(tx + 0.5, ty + 0.5, cw - 1, ch - 1);

      ctx.fillStyle = tokens.copper;
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      ctx.fillText(title, tx + 10, ty + 8);
      ctx.fillStyle = tokens.text;
      ctx.fillText(sub, tx + 10, ty + 24);
      ctx.restore();
    }

    function draw(ctx, frame) {
      if (!frame.w || !frame.h) return;
      const tokens = readTokens();
      computeStates(frame);
      const activeCraft = hovered || focused;

      // 1. Inclined orbital tracks
      craftStates.forEach((st) => drawOrbitTrack(ctx, st, tokens, st === activeCraft));
      // 2. Back-pass satellites (occluded behind NASA planet)
      craftStates.filter((st) => st.z < 0).forEach((st) => {
        drawWakeTrail(ctx, st, frame.enter);
        drawSpacecraft(ctx, st, tokens, frame.t);
      });
      // 3. Single NASA planetary disc + solar terminator
      drawPlanet(ctx, tokens);
      // 4. Front-pass satellites (in front of NASA planet)
      craftStates.filter((st) => st.z >= 0).forEach((st) => {
        drawWakeTrail(ctx, st, frame.enter);
        drawSpacecraft(ctx, st, tokens, frame.t);
      });
      // 5. Outward non-colliding telemetry callouts
      drawCallouts(ctx, frame, tokens, activeCraft);
      // 6. Active hover / focus CAD target lock-on
      if (activeCraft) {
        drawLockOnReticle(ctx, activeCraft, frame, tokens);
      }
    }

    function hitTest(e) {
      const r = canvas.getBoundingClientRect();
      const x = e.clientX - r.left;
      const y = e.clientY - r.top;
      let best = null;
      let minDist = 28;
      craftStates.forEach((st) => {
        const d = Math.hypot(st.x - x, st.y - y);
        if (d < minDist) {
          minDist = d;
          best = st;
        }
      });
      return best;
    }

    function syncPause() {
      if (loop) {
        loop.pause(!!(hovered || focused));
        loop.redraw();
      }
    }

    function onMove(e) {
      hovered = hitTest(e);
      canvas.style.cursor = hovered ? "pointer" : "";
      syncPause();
    }
    function onLeave() {
      hovered = null;
      canvas.style.cursor = "";
      syncPause();
    }
    function onClick(e) {
      const hit = hitTest(e);
      if (hit && opts.onSelect) opts.onSelect(hit.slot);
    }

    canvas.addEventListener("pointermove", onMove);
    canvas.addEventListener("pointerleave", onLeave);
    canvas.addEventListener("click", onClick);

    // Accessible hidden list for keyboard & screen readers
    const srList = document.createElement("ul");
    srList.className = "xw-orbit__list";
    srList.setAttribute("aria-label", "Language satellites in orbit");
    ORBIT_SLOTS.forEach((slot) => {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = `${slot.code} ${slot.name} (${slot.role})`;
      btn.addEventListener("focus", () => {
        focused = craftStates.find((s) => s.slot.key === slot.key) || null;
        syncPause();
      });
      btn.addEventListener("blur", () => { focused = null; syncPause(); });
      btn.addEventListener("click", () => { if (opts.onSelect) opts.onSelect(slot); });
      li.appendChild(btn);
      srList.appendChild(li);
    });
    if (host) host.appendChild(srList);

    loop = XW.canvasLoop(canvas, draw, { onResize: layout });

    return {
      update(byLanguage, fpPct) {
        metricsByLang = {};
        (byLanguage || []).forEach((row) => {
          metricsByLang[row.language] = row;
        });
        if (typeof fpPct === "number") fastPathPct = fpPct;
        if (loop) loop.redraw();
      },
      ping(lang) {
        pingLang = lang || "";
        pingUntil = performance.now() + 2600;
        if (loop) loop.redraw();
      },
      destroy() {
        if (loop) loop.destroy();
        srList.remove();
        canvas.removeEventListener("pointermove", onMove);
        canvas.removeEventListener("pointerleave", onLeave);
        canvas.removeEventListener("click", onClick);
      },
    };
  }

  window.SpeakSatellites = { create: createSatelliteConstellation };
})();
