/* WaterMusic — หน้าจอใหญ่: เครื่องเล่น YouTube (ซ้าย) + คิวสด (ขวา) */
(function () {
  const $ = (s) => document.querySelector(s);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
    del(k) { try { localStorage.removeItem(k); } catch (_) {} },
  };

  const segs = location.pathname.split("/").filter(Boolean);
  const hostIdx = segs.indexOf("host");
  const pathKey = decodeURIComponent(hostIdx >= 0 && segs[hostIdx + 1] ? segs[hostIdx + 1] : "");
  let ROOM = pathKey;
  let token = store.get("wm.hostToken." + ROOM) || "";
  let S = null, es = null, closed = false, started = false;
  let hostSessionEstablished = false; // เคยยืนยันตัวเป็น host สำเร็จในรอบนี้ — ใช้จำแนก "โดนแย่ง" จาก "token โทรม"
  let selfClosing = false; // สั่งปิดห้องเอง — ใช้แยก "ห้องหมดอายุเอง" จาก "ผู้ใช้ปิดเอง"
  const selfClosedKey = () => "wm.selfClosed." + ROOM;
  function closedMsg() {
    // ใช้ตัวแปร selfClosing โดยตรง (กัน localStorage ถูกบล็อก/เขียนไม่สำเร็จแบบเงียบ ๆ)
    return selfClosing || store.get(selfClosedKey())
      ? "ห้องนี้ถูกปิดแล้ว"
      : "ห้องนี้หมดอายุแล้ว เปิดห้องใหม่ด้วยชื่อเดิมได้เลย";
  }
  let volume = parseInt(store.get("wm.vol") || "100", 10) || 100;
  let lastNowId = null, lastCmdSeq = 0;

  const joinUrl = () => location.origin + "/r/" + encodeURIComponent(ROOM);
  // ชื่อห้อง case-sensitive: เก็บตามที่พิมพ์ (ตัดเฉพาะยาวเกิน 40)
  const cleanName = (v) => (v || "").trim().slice(0, 40);

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function fmt(sec) {
    if (sec == null) return "สด";
    sec = Math.max(0, Math.round(sec || 0));
    return Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0");
  }

  const TIC = {
    ok: '<svg class="tic" viewBox="0 0 24 24"><path d="M5 13l4.5 4.5L19 7.5"/></svg>',
    err: '<svg class="tic" viewBox="0 0 24 24"><path d="M6 6l12 12"/><path d="M18 6L6 18"/></svg>',
    info: '<svg class="tic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 7.5v.7"/></svg>',
  };
  const activeToasts = new Set();

  function dismissToast(t) {
    if (!t || t.classList.contains("dismiss")) return;
    clearTimeout(t._kill);
    activeToasts.delete(t);
    t.classList.remove("show");
    t.classList.add("dismiss"); /* fade-out พร้อมเฟดอินของใหม่ที่ตำแหน่งเดียวกัน (cross-fade ไม่ใช่ stack) */
    t.addEventListener("transitionend", (e) => {
      if (e.propertyName === "opacity") t.remove();
    }, { once: true });
    setTimeout(() => t.remove(), 700);
  }

  function toast(msg, kind) {
    for (const old of activeToasts) dismissToast(old);
    const k = kind === "ok" ? "ok" : kind === "err" ? "err" : "info";
    const t = document.createElement("div");
    t.className = "toast " + k;
    t.innerHTML = TIC[k] + "<span></span>";
    t.lastChild.textContent = window.t(msg);
    document.body.appendChild(t);
    activeToasts.add(t);
    requestAnimationFrame(() => requestAnimationFrame(() => t.classList.add("show")));
    t._kill = setTimeout(() => dismissToast(t), 2800);
  }

  function gateError(msg) { $("#gateErr").textContent = window.t(msg || ""); }

  async function post(path, body, quiet) {
    const r = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({ room: ROOM, token }, body || {})),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) {
      const sessionGone = started && !selfClosing && [401, 404, 410].includes(r.status);
      if (sessionGone) handleHostSessionStatus(r.status).catch(() => {});
      if (!quiet && !sessionGone) toast(j.error || "เกิดข้อผิดพลาด", "err");
      throw new Error(j.error || "เกิดข้อผิดพลาด");
    }
    return j;
  }
  const report = (body) => post("/wm/host/pos", body, true).catch(() => {});

  // ---------------------------------------------------------------- //
  // ประตูเข้า: ยึดอุปกรณ์นี้เป็นจอใหญ่
  // ---------------------------------------------------------------- //
  $("#pwKey").value = ROOM;
  $("#gateUrl").textContent = joinUrl();

  function openGate(msg) {
    $("#startOv").classList.remove("hidden");
    if (msg) gateError(msg);
  }

  async function claim(force) {
    gateError("");
    const key = cleanName($("#pwKey").value);
    const password = $("#pw").value;
    if (!key) return gateError("ใส่ชื่อห้องก่อน");
    if (!password) return gateError("ใส่รหัสห้องก่อน (ถ้าเป็นห้องใหม่ ตั้งเองได้เลย)");
    try {
      const r = await fetch("/wm/host/claim", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room: key, password, force }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        if (r.status === 409) {
          $("#takeBtn").classList.remove("hidden");
          return gateError("ห้องนี้มีจอใหญ่อยู่แล้ว จะให้เครื่องนี้ยึดจอแทนไหม?");
        }
        return gateError(j.error || "ยึดห้องไม่สำเร็จ");
      }
      token = j.token;
      store.set("wm.hostToken." + j.room, token);
      if (j.room !== ROOM) return (location.href = "/host/" + encodeURIComponent(j.room));
      closed = false;
      hostSessionEstablished = true;
      selfClosing = false;
      store.del(selfClosedKey());
      $("#startLabel").textContent = window.t("เปิดห้อง");
      $("#gateErr").textContent = "";
      if (j.created) toast("เปิดห้องแล้ว อย่าลืมรหัสห้องที่ตั้งไว้นะ", "ok");
      $("#startOv").classList.add("hidden");
      start();
    } catch (e) {
      gateError(e.message);
    }
  }

  $("#gateForm").onsubmit = (e) => { e.preventDefault(); claim(false); };
  $("#takeBtn").onclick = (e) => { e.preventDefault(); claim(true); };

  async function verifySession() {
    try {
      const r = await fetch("/wm/host/check?room=" + encodeURIComponent(ROOM) + "&token=" + encodeURIComponent(token));
      if (r.ok) {
        hostSessionEstablished = true;
        $("#startOv").classList.add("hidden");
        return start();
      }
      if (r.status === 404 || r.status === 410) {
        return showClosed(closedMsg());
      }
      if (r.status === 401) return showSessionExpired();
    } catch (_) {}
    token = "";
    store.del("wm.hostToken." + ROOM);
    openGate("เซสชันหมดอายุ  ใส่รหัสห้องอีกครั้ง");
  }

  // ---------------------------------------------------------------- //
  // ข้อมูลสด
  // ---------------------------------------------------------------- //
  let esFallback = false;
  let reconnectTimer = null;
  let sessionCheckRunning = false;

  function scheduleReconnect(delay) {
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, delay);
  }

  async function roomStillExists() {
    try {
      const r = await fetch("/wm/room?room=" + encodeURIComponent(ROOM));
      return r.status !== 404 && r.status !== 410;
    } catch (_) {
      return true;
    }
  }

  async function checkHostSession() {
    if (sessionCheckRunning || closed || !started) return;
    sessionCheckRunning = true;
    try {
      const r = await fetch(
        "/wm/host/check?room=" + encodeURIComponent(ROOM) + "&token=" + encodeURIComponent(token)
      );
      if (r.status === 404 || r.status === 410) {
        if (!closed) showClosed(closedMsg());
      } else if (r.status === 401) {
        await handle401();
      }
    } catch (_) {
      // เครือข่ายขัดข้องชั่วคราว: คงหน้าไว้และลอง SSE ใหม่
    } finally {
      sessionCheckRunning = false;
    }
  }

  async function handle401() {
    if (hostSessionEstablished && await roomStillExists()) {
      showTakeover();
    } else {
      showSessionExpired();
    }
  }

  async function handleHostSessionStatus(status) {
    if (status === 401) await handle401();
    else if (status === 404 || status === 410) {
      if (!closed) showClosed(closedMsg());
    }
  }

  function connect() {
    // เข้าระบบด้วย cookie (HttpOnly) — โทเคนไม่ต้องอยู่ใน URL/ประวัติ
    const url = "/wm/events?role=host&room=" + encodeURIComponent(ROOM) +
      (esFallback && token ? "&token=" + encodeURIComponent(token) : "");
    const source = new EventSource(url);
    es = source;
    source.addEventListener("state", (e) => {
      if (closed || es !== source) return;
      S = JSON.parse(e.data);
      if (S.closed) return showClosed(closedMsg());
      render();
      handleCmd();
      syncPlayer();
    });
    source.addEventListener("closed", (e) => {
      if (es !== source) return;
      source.close();
      const reason = (JSON.parse(e.data || "{}") || {}).reason;
      showClosed(
        reason === "timeout"
          ? closedMsg()
          : "ห้องนี้ถูกปิดแล้ว"
      );
    });
    source.onerror = () => {
      if (es !== source) return;
      source.close();
      es = null;
      if (closed) return;
      if (!esFallback && token) {
        // เบราว์เซอร์บล็อกคุกกี้ — ถอยไปใช้ช่องทางโทเคนเดิม
        esFallback = true;
        scheduleReconnect(300);
      } else {
        scheduleReconnect(2500);
      }
      checkHostSession();
    };
    fetch("/wm/room?room=" + encodeURIComponent(ROOM))
      .then((r) => (r.ok ? r.json() : null))
      .then((s) => {
        if (s && !S && !closed) {
          S = s;
          render();
          // state มาแล้ว (pos/at) ค่อยสร้าง/เริ่ม player ได้ถูกต้อง ได้ต่อเพลง-เวลาเดิม
          syncPlayer();
        }
      })
      .catch(() => {});
  }

  function returnToGate(msg, roomClosed) {
    // ไม่ใช่ทางตัน: โชว์ฟอร์มอีกครั้งพร้อมปุ่ม "เปิดห้องใหม่" ได้ทันที
    closed = true;
    started = false;
    clearTimeout(reconnectTimer);
    if (es) { try { es.close(); } catch (_) {} }
    es = null;
    token = "";
    store.del("wm.hostToken." + ROOM);
    // หยุดเพลง + ล้าง player/คิว/QR ไม่ให้อะไรค้าง (เสียง/รายการ/โค้ดสแกน)
    try { if (playerReady && player && player.stopVideo) player.stopVideo(); } catch (_) {}
    try { if (player && player.destroy) player.destroy(); } catch (_) {}
    const plainFrame = document.querySelector("#stage iframe.plain");
    if (plainFrame) plainFrame.remove();
    const tapBtn = document.querySelector("#stage .tapplay");
    if (tapBtn) tapBtn.remove();
    player = null; playerReady = false; currentId = null;
    stuckSince = 0; endedNudgeAt = 0; errRetries = 0;
    S = null;
    $("#queue").innerHTML = "";
    $("#qcount").textContent = "";
    $("#nowTitle").textContent = window.t("ยังไม่มีเพลง");
    $("#prog").style.width = "0";
    $("#pos").textContent = "0:00";
    $("#dur").textContent = "0:00";
    $("#banner").classList.add("hidden");
    ["#qrBig", "#qrSmall"].forEach((sel) => {
      const el = $(sel);
      if (el) { el.removeAttribute("src"); el.hidden = true; }
    });
    ["#urlBig", "#urlSmall", "#keyBig", "#keySmall", "#guestCount"].forEach((sel) => {
      const el = $(sel);
      if (el) el.textContent = "";
    });
    $("#startOv").classList.remove("hidden");
    $("#pwKey").value = ROOM || cleanName($("#pwKey").value);
    $("#pw").value = "";
    $("#gateErr").textContent = window.t(msg || (roomClosed ? "ห้องนี้ถูกปิดแล้ว" : "เซสชันหมดอายุ  ใส่รหัสห้องอีกครั้ง"));
    $("#startLabel").textContent = window.t(roomClosed ? "เปิดห้องใหม่" : "เปิดห้อง");
    $("#takeBtn").classList.add("hidden");
    document.title = "WaterMusic";
    $("#pw").focus();
  }

  function showClosed(msg) {
    // ปิดห้องเอง: override เป็น "ห้องนี้ถูกปิดแล้ว" เสมอ ไม่ว่า caller ไหนจะส่งข้อความอะไรมา
    if (selfClosing) msg = "ห้องนี้ถูกปิดแล้ว";
    returnToGate(msg, true);
  }
  function showSessionExpired() {
    returnToGate("เซสชันหมดอายุ  ใส่รหัสห้องอีกครั้ง", false);
  }
  function showTakeover() {
    returnToGate("", false);
    $("#gateErr").textContent = "";
    $("#takeoverOv").classList.remove("hidden");
    const ok = $("#takeoverOk");
    if (ok) ok.focus();
  }
  $("#takeoverOk").addEventListener("click", () => {
    $("#takeoverOv").classList.add("hidden");
  });

  // ---------------------------------------------------------------- //
  // แสดงผล
  // ---------------------------------------------------------------- //
  function songRow(it, extra, num) {
    return `<div class="song">
      ${num !== undefined && num !== "" ? `<div class="num">${num}</div>` : ""}
      <img src="${esc(it.thumb)}" alt="" loading="lazy">
      <div class="meta"><div class="title">${esc(it.title)}</div>
        <div class="sub">${esc(it.author)}${it.duration != null ? '<span class="sep"></span>' + fmt(it.duration) : ""}</div></div>
      ${extra || ""}</div>`;
  }

  function render() {
    if (!S) return;

    // แจ้งว่ามีคลิปเล่นไม่ได้ถูกข้าม (host แจ้งเองจาก onError อยู่แล้ว จึงเว้นช่วงซ้ำ)
    if (S.lastSkip && S.lastSkip.at > lastSkipSeen) {
      lastSkipSeen = S.lastSkip.at;
      if (Date.now() - skipToastAt > 3000) toast("ไม่สามารถเล่นวีดีโอได้", "err");
    }

    const now = S.now;
    $("#idle").classList.toggle("hidden", !!now);
    $("#nowTitle").innerHTML = now ? esc(now.title) : window.t("ยังไม่มีเพลง");
    document.title = "WaterMusic";

    const playing = S.playback.playing;
    const playLabel = $("#cPlayLabel");
    if (playLabel) playLabel.textContent = window.t(playing ? "หยุด" : "เล่น");
    const playIcon = $("#cPlay use");
    if (playIcon) playIcon.setAttribute("href", playing ? "#i-pause" : "#i-play");
    $("#cPlay").disabled = !now;
    $("#cSkip").disabled = !now;
    const accL = $("#cAcceptLabel");
    if (accL) accL.textContent = window.t(S.accepting === false ? "เปิดรับเพลง" : "หยุดรับเพลง");

    $("#guestCount").textContent = (S.guests || 0) + " " + window.t("ออนไลน์");
    $("#qcount").textContent = S.queue.length ? S.queue.length + " " + window.t("เพลง") : "";
    $("#queue").innerHTML = S.queue.length
      ? S.queue.map((it, i) =>
          songRow(
            it,
            `<div class="tools">
              <button data-move="up" data-id="${esc(it.id)}" ${i === 0 ? "disabled" : ""}><svg class="ic"><use href="#i-up"></use></svg>ขึ้น</button>
              <button data-move="down" data-id="${esc(it.id)}" ${i === S.queue.length - 1 ? "disabled" : ""}><svg class="ic"><use href="#i-down"></use></svg>ลง</button>
              <button class="rm" data-remove="${esc(it.id)}"><svg class="ic"><use href="#i-trash"></use></svg>ลบ</button>
            </div>`,
            i + 1
          )).join("")
      : '<div class="empty muted">ยังไม่มีเพลง  ให้ทุกคนเพิ่มเพลงเข้ามา</div>';

    if (now && now.id !== lastNowId) {
      lastNowId = now.id;
      banner("กำลังเล่น", now.title || "");
    }

    if (window.translatePage) window.translatePage();
    syncStageToQrFrame();
    tick();
  }

  function banner(t, b) {
    $("#banner").classList.remove("hidden");
    $("#bT").textContent = window.t(t);
    $("#bB").textContent = b;
    clearTimeout(banner._t);
    banner._t = setTimeout(() => $("#banner").classList.add("hidden"), 5200);
  }

  function tick() {
    if (!S || !S.now) {
      $("#prog").style.width = "0";
      $("#pos").textContent = "0:00";
      $("#dur").textContent = "0:00";
      return;
    }
    const pb = S.playback;
    const running = pb.playing && S.hostActive !== false;
    let pos = 0;
    if (playerReady && player && player.getCurrentTime) {
      try { pos = player.getCurrentTime() || 0; } catch (_) { pos = 0; }
    } else {
      pos = pb.pos + (running ? Math.max(0, Date.now() / 1000 - pb.at) : 0);
    }
    let dur = 0;
    if (playerReady && player.getDuration) {
      try { dur = player.getDuration() || 0; } catch (_) {}
    }
    dur = dur || pb.dur || S.now.duration || 0;
    if (dur) pos = Math.min(pos, dur);
    $("#prog").style.width = dur ? Math.min(100, (pos / dur) * 100) + "%" : "0";
    $("#pos").textContent = fmt(pos);
    $("#dur").textContent = fmt(dur);
  }
  setInterval(tick, 1000);

  // ---------------------------------------------------------------- //
  // เครื่องเล่น YouTube (ฝั่งซ้าย)
  // ---------------------------------------------------------------- //
  let player = null, playerReady = false, ytReady = false, currentId = null;
  let apiRequested = false, apiRequestedAt = 0, fbTimer = null, plainStart = 0;
  let lastLoadAt = 0, skipToastAt = 0, lastSkipSeen = 0, stuckSince = 0, errRetries = 0;
  let lastPosSent = 0, lastPosSentAt = 0;

  // Safari/iPad (และบางเบราว์เซอร์) บังคับต้องมี user gesture ก่อนเล่นเสียง
  // — แตะ/คลิก/พิมพ์อะไรก็ได้ ปลดล็อกเล่นทันทีถ้ายังค้างอยู่ (คงไว้ถาวร ไม่โดน gesture ที่ไม่เกี่ยวข้องกินไป)
  function unlockPlaybackOnce() {
    if (!S || !S.now || !S.playback.playing || !playerReady || !player) return;
    try {
      const st = player.getPlayerState();
      const idle = st === YT.PlayerState.UNSTARTED || st === YT.PlayerState.CUED || st === YT.PlayerState.PAUSED;
      if (idle) player.playVideo();
    } catch (_) {}
  }
  ["pointerdown", "keydown", "touchstart"].forEach((evt) =>
    document.addEventListener(evt, unlockPlaybackOnce, { passive: true })
  );

  // "เต็มจอ" สั่งจากผู้ดูแลระยะไกล = บราวเซอร์ไม่ยอมให้ขอเต็มจอระดับ OS ตรง ๆ (policy บังคับต้องมี user gesture
  // บนเอกสารเดียวกับที่จะเต็มจอ) — เลยได้แค่ fallback จำลอง (immersive) ไปก่อน แล้วพอ "มีคนแตะ/คลิกจริง"
  // บนเครื่อง host ทีหลัง ระบบค่อยยกระดับเป็นเต็มจอจริงให้อัตโนมัติ (ไม่ต้องกดซ้ำเอง)
  function tryUpgradeFullscreenFromGesture() {
    if (!S || !S.fullscreen || fsElement()) return;
    const el = document.documentElement;
    const req = el.requestFullscreen || el.webkitRequestFullscreen;
    if (!req) return;
    try {
      const p = req.call(el);
      if (p && p.then) {
        p.then(() => { document.body.classList.remove("immersive"); }).catch(() => {});
      } else {
        document.body.classList.remove("immersive");
      }
    } catch (_) {}
  }
  ["pointerdown", "keydown", "touchstart"].forEach((evt) =>
    document.addEventListener(evt, tryUpgradeFullscreenFromGesture, { passive: true })
  );

  // ปิดคำบรรยายอัตโนมัติทุกครั้งที่คลิปใหม่เริ่ม
  function killCaptions() {
    try {
      if (playerReady && player && player.unloadModule) player.unloadModule("captions");
    } catch (_) {}
  }

  window.onYouTubeIframeAPIReady = function () {
    ytReady = true;
    ensurePlayer();
  };

  function loadYTApi() {
    if (apiRequested) return;
    apiRequested = true;
    apiRequestedAt = Date.now();
    const tag = document.createElement("script");
    tag.src = "https://www.youtube.com/iframe_api";
    tag.onerror = () => toast("โหลดตัวเล่น YouTube ไม่สำเร็จ", "err");
    document.head.appendChild(tag);
    clearTimeout(fbTimer);
    fbTimer = setTimeout(() => {
      if (!playerReady && !player && S && S.now) {
        mountPlainEmbed(S.now.videoId);
        toast("ใช้ตัวเล่นแบบง่าย ควบคุมด้วยปุ่มของ YouTube เอง", "");
      }
    }, 5000);
  }

  function mountPlainEmbed(id) {
    const stage = $("#stage");
    if (!stage || !id || stage.querySelector("iframe.plain")) return;
    const frame = document.createElement("iframe");
    frame.className = "plain";
    frame.src = "https://www.youtube.com/embed/" + encodeURIComponent(id) + "?rel=0&playsinline=1&autoplay=1&cc_load_policy=0";
    frame.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
    frame.allowFullscreen = true;
    stage.insertBefore(frame, $("#idle"));
    player = { plain: true };
    plainStart = Date.now();
    $("#idle").classList.add("hidden");
  }

  function tapToPlay() {
    const stage = $("#stage");
    if (!stage || stage.querySelector(".tapplay")) return;
    const btn = document.createElement("button");
    btn.className = "btn tapplay";
    btn.innerHTML = '<svg class="ic solid"><use href="#i-play"></use></svg> ' + window.t("แตะเพื่อเล่น");
    btn.onclick = () => {
      try { player && player.playVideo && player.playVideo(); } catch (_) {}
      report({ playing: true });
      btn.remove();
    };
    stage.appendChild(btn);
  }

  function ensurePlayer() {
    if (player || !S || !S.now) return;
    if (!ytReady) {
      loadYTApi();
      if (apiRequestedAt && Date.now() - apiRequestedAt > 5000) {
        mountPlainEmbed(S.now.videoId);
      }
      return;
    }
    lastLoadAt = Date.now();
    // เริ่ม/ต่อจาเวลาที่ค้างไว้ก่อนหน้า refresh (pos + วินาทีที่เดินไปแล้ว) + อนุญาต autoplay ใน iframe
    const pb0 = (S && S.playback) || {};
    let startSec = 0;
    if (pb0.pos != null && pb0.at) {
      const elapsed = pb0.playing ? Math.max(0, Date.now() / 1000 - pb0.at) : 0;
      startSec = Math.max(0, Math.floor((pb0.pos || 0) + elapsed));
    }
    player = new YT.Player("player", {
      width: "100%",
      height: "100%",
      videoId: S.now.videoId,
      playerVars: {
        rel: 0, playsinline: 1, modestbranding: 1, cc_load_policy: 0, origin: location.origin,
        autoplay: 1,
        ...(startSec > 0 ? { start: startSec } : {}),
      },
      attributes: { allow: "autoplay" },
      events: {
        onReady: () => {
          try {
            playerReady = true;
            lastLoadAt = Date.now();
            killCaptions();
            player.setVolume(volume);
            currentId = S.now ? S.now.videoId : null;
            // เผื่อบางเบราว์เซอร์ต้องการให้ iframe มี allow="autoplay" ชัด ๆ (Safari/iPad) เพิ่มเองอีกครั้ง
            try {
              const frame = $("#stage iframe.plain") || $("#stage") && $("#stage").querySelector("iframe");
              if (frame) frame.setAttribute("allow", "autoplay");
            } catch (_) {}
            if (S.playback.playing) player.playVideo();
            // ถ้าบราวเซอร์บล็อกเล่นอัตโนมัติ ให้ปุ่มกดเล่นแทน (ครอบคลุม UNSTARTED/CUED ไม่ใช่แค่ PAUSED)
            setTimeout(() => {
              try {
                const st = player.getPlayerState();
                const idle = st === YT.PlayerState.UNSTARTED || st === YT.PlayerState.CUED || st === YT.PlayerState.PAUSED;
                if (S.playback.playing && idle) tapToPlay();
              } catch (_) {}
            }, 1800);
          } catch (_) {}
        },
        onStateChange: (e) => {
          const cur = () => { try { return player.getCurrentTime() || 0; } catch (_) { return 0; } };
          if (e.data === YT.PlayerState.ENDED) {
            lastLoadAt = Date.now();   // กัน pause ผีหลังจบเพลง
            report({ ended: true, pos: 0, playing: true });
          } else if (e.data === YT.PlayerState.PLAYING) {
            errRetries = 0;
            killCaptions();
            report({ playing: true, pos: cur() });
            const tp = document.querySelector("#stage .tapplay");
            if (tp) tp.remove();
          } else if (e.data === YT.PlayerState.PAUSED) {
            // "หยุด" ชั่วขณะระหว่างเปลี่ยนคลิป = ไม่นับ (กันเพลงใหม่ถูกดับ)
            if (Date.now() - lastLoadAt > 2500) report({ playing: false, pos: cur() });
          }
        },
        onError: () => {
          // เล่นไม่ได้ — หน่วง 1s แล้วโหลดคลิปใหม่ รวม 3 ครั้ง ก่อนข้ามพร้อมแจ้ง (failed)
          errRetries += 1;
          if (S && S.now && errRetries <= 3) {
            setTimeout(() => {
              try {
                if (!S || !S.now) return;
                lastLoadAt = Date.now();
                killCaptions();
                player.loadVideoById(S.now.videoId);
              } catch (_) {}
            }, 1000);
            return;
          }
          errRetries = 0;
          skipToastAt = Date.now();
          toast("ไม่สามารถเล่นวีดีโอได้", "err");
          report({ ended: true, error: true, pos: 0, playing: true });
        },
      },
    });
  }

  function syncPlayer() {
    ensurePlayer();
    if (player && player.plain && S) {
      const fid = S.now ? S.now.videoId : null;
      if (fid && fid !== currentId) {
        currentId = fid;
        const frame = $("#stage").querySelector("iframe.plain");
        if (frame) {
          frame.src = "https://www.youtube.com/embed/" + encodeURIComponent(fid) + "?rel=0&playsinline=1&autoplay=1&cc_load_policy=0";
        }
        plainStart = Date.now();
      }
      return;
    }
    if (!playerReady || !player || !S) return;
    const nowId = S.now ? S.now.videoId : null;
    try {
      if (nowId !== currentId) {
        currentId = nowId;
        const staleTap = document.querySelector("#stage .tapplay");
        if (staleTap) staleTap.remove();
        if (!nowId) return player.stopVideo();
        lastLoadAt = Date.now();
        errRetries = 0;
        if (S.playback.playing) {
          player.loadVideoById(nowId);
          setTimeout(killCaptions, 500);
          // loadVideoById พยายามเล่นเองอยู่แล้ว แต่ถ้าโดนบล็อก ให้สั่งซ้ำอีกครั้ง
          setTimeout(() => {
            try {
              if (S.playback.playing) player.playVideo();
            } catch (_) {}
          }, 700);
        } else {
          player.cueVideoById(nowId);
          player.pauseVideo();
          setTimeout(killCaptions, 500);
        }
        return;
      }
      if (!nowId) return;
      // เล่นต่อเมื่อระบบบอกว่า "กำลังเล่น" — การหยุดเป็นหน้าที่ปุ่ม/เครื่องเล่นโดยตรง
      const st = player.getPlayerState();
      if (S.playback.playing && st !== YT.PlayerState.PLAYING &&
          st !== YT.PlayerState.BUFFERING && st !== YT.PlayerState.ENDED) {
        player.playVideo();
      }
    } catch (_) {}
  }

  // รายงานสถานะ "จริง" ของเครื่องเล่น — ห้ามฟันธง "หยุด" ในช่วงเปลี่ยนคลิป
  // (จุดที่ทำให้เพลงใหม่ถูกดับ ไม่เล่นเอง)
  setInterval(() => {
    if (!S || !S.now) return;
    if (player && player.plain) {
      // ตัวเล่นแบบง่ายอ่านเวลาไม่ได้ — ไล่เวลาโดยประมาณ
      report({ pos: (Date.now() - plainStart) / 1000, playing: true });
      return;
    }
    if (!playerReady) return;
    try {
      const st = player.getPlayerState();
      const playing = st === YT.PlayerState.PLAYING || st === YT.PlayerState.BUFFERING;
      const paused = st === YT.PlayerState.PAUSED;
      if (!playing && !paused) return;                       // ENDED/UNSTARTED/CUED = ช่วงเปลี่ยนเพลง
      if (paused && Date.now() - lastLoadAt < 2500) return;   // pause ผีระหว่างโหลด
      const t = player.getCurrentTime() || 0;
      report({
        pos: t,
        dur: player.getDuration() || 0,
        playing,
      });
      lastPosSent = t;
      lastPosSentAt = Date.now();
    } catch (_) {}
  }, 3000);

  // ลาก/seek วิดีโอ = เวลากระโดด — แจ้งทุกจอทันที ไม่ต้องรอรอบรายงาน
  setInterval(() => {
    if (!S || !S.now || !playerReady || !player || !lastPosSentAt) return;
    try {
      const t = player.getCurrentTime() || 0;
      const expected = lastPosSent + (S.playback.playing ? (Date.now() - lastPosSentAt) / 1000 : 0);
      if (Math.abs(t - expected) > 2.2) {
        const st = player.getPlayerState();
        const nowPlaying = st === YT.PlayerState.PLAYING || st === YT.PlayerState.BUFFERING;
        report({ pos: t, dur: player.getDuration() || 0, playing: nowPlaying });
        lastPosSent = t;
        lastPosSentAt = Date.now();
      }
    } catch (_) {}
  }, 1000);

  // เล่นอัตโนมัติ: บราวเซอร์ทีวีมักบล็อก autoplay ของเพลงใหม่ — คอยสั่งเล่นซ้ำจนกว่าจะติด
  setInterval(() => {
    if (!S || !S.now || !S.playback.playing || !playerReady || !player) { stuckSince = 0; return; }
    try {
      const st = player.getPlayerState();
      const idle = st === YT.PlayerState.UNSTARTED || st === YT.PlayerState.CUED || st === YT.PlayerState.PAUSED;
      if (!idle) { stuckSince = 0; return; }
      player.playVideo();
      // ค้างนานเกิน 5 วิ = โหลดไม่เข้าจริง ๆ ให้ยิงคลิปเดิมใหม่ทั้งคลิป
      if (!stuckSince) stuckSince = Date.now();
      else if (Date.now() - stuckSince > 5000) {
        stuckSince = 0;
        lastLoadAt = Date.now();
        killCaptions();
        try { player.loadVideoById(S.now.videoId); } catch (_) {}
        banner("กำลังลองเล่นอีกครั้ง", S.now.title || "");
        return;
      }
      // ถ้ายังไม่เล่นอีกใน 1.4 วิ = ถูกบล็อกแน่ ๆ ให้ปุ่มแตะเล่นแทน (ครอบคลุม UNSTARTED/CUED ด้วย)
      setTimeout(() => {
        try {
          const s2 = player.getPlayerState();
          const idle2 = s2 === YT.PlayerState.UNSTARTED || s2 === YT.PlayerState.CUED || s2 === YT.PlayerState.PAUSED;
          if (S.playback.playing && idle2) tapToPlay();
        } catch (_) {}
      }, 1400);
    } catch (_) {}
  }, 2500);

  // เผื่อรายงาน "เพลงจบ" รอบแรกลอยหาย — ถ้าเครื่องเล่นค้างที่ ENDED นานผิดปกติ
  // แต่ระบบยังไม่ไปเพลงถัดไป ให้แจ้งซ้ำ (จำกัดความถี่ครั้งละ 3 วินาที)
  let endedNudgeAt = 0;
  setInterval(() => {
    if (!S || !S.now || !playerReady || !player) return;
    try {
      const st = player.getPlayerState();
      if (st !== YT.PlayerState.ENDED) { endedNudgeAt = 0; return; }
      if (S.now.videoId !== currentId) return;   // มีเพลงใหม่แล้ว ระบบเดินหน้าแล้ว
      if (endedNudgeAt && Date.now() - endedNudgeAt < 3000) return;
      endedNudgeAt = Date.now();
      report({ ended: true, pos: 0, playing: true });
    } catch (_) {}
  }, 1500);

  function setVolume(v) {
    volume = Math.max(0, Math.min(100, v));
    store.set("wm.vol", String(volume));
    try { if (playerReady) player.setVolume(volume); } catch (_) {}
    toast(window.t("ความดัง") + " " + volume + "%");
  }

  function togglePlay() {
    if (!playerReady) return;
    try {
      const st = player.getPlayerState();
      const cur = player.getCurrentTime() || 0;
      if (st === YT.PlayerState.PLAYING || st === YT.PlayerState.BUFFERING) {
        player.pauseVideo();
        report({ playing: false, pos: cur });
      } else {
        player.playVideo();
        report({ playing: true, pos: cur });
      }
    } catch (_) {}
  }

  function restart() {
    if (!playerReady) return;
    try {
      player.seekTo(0, true);
      player.playVideo();
      report({ pos: 0, playing: true });
      toast("เริ่มใหม่ตั้งแต่ต้น", "ok");
    } catch (_) {}
  }

  function handleCmd() {
    if (!S || !S.cmd || started !== true) return;
    if (S.cmd.seq === lastCmdSeq) return;
    lastCmdSeq = S.cmd.seq;
    const a = S.cmd.action;
    if (a === "toggle") togglePlay();
    else if (a === "restart") restart();
    else if (a === "volup") setVolume(volume + 10);
    else if (a === "voldown") setVolume(volume - 10);
    else if (a === "fullscreen") toggleFullscreen();
  }

  // ---------------------------------------------------------------- //
  // ปุ่มควบคุม + จัดการคิว
  // ---------------------------------------------------------------- //
  $("#cPlay").onclick = togglePlay;
  $("#cSkip").onclick = async () => {
    if (!S || !S.now) return;
    try {
      await post("/wm/skip", { id: S.now.id });
      toast("ข้ามแล้ว", "ok");
    } catch (_) {}
  };
  $("#cRestart").onclick = restart;
  $("#cVolUp").onclick = () => setVolume(volume + 10);
  $("#cVolDown").onclick = () => setVolume(volume - 10);
  // ---- เต็มจอ: เข้า/ออกได้จากปุ่มเราเสมอ (ป้ายสลับตามสถานะจริง รวม F11) ----
  let lastFsState = null;
  function fsElement() {
    return document.fullscreenElement || document.webkitFullscreenElement || null;
  }
  function fsActive() {
    return !!(fsElement() || document.body.classList.contains("immersive"));
  }
  // ให้กล่องวิดีโอสูงเท่ากับแผง QR (กรอบสีน้ำเงินทั้งใบ) เป๊ะ ๆ (เฉพาะตอนสองคอลัมน์ข้างกัน)
  function syncStageToQrFrame() {
    const stage = $("#stage");
    const card = $(".join-card");
    if (!stage || !card) return;
    const sideBySide =
      window.matchMedia("(orientation: landscape)").matches &&
      !document.body.classList.contains("immersive");
    if (!sideBySide) {
      stage.style.height = "";
      return;
    }
    const h = card.getBoundingClientRect().height;
    if (h > 0) stage.style.height = Math.round(h) + "px";
  }
  if (window.ResizeObserver) {
    const cardObserver = new ResizeObserver(() => syncStageToQrFrame());
    cardObserver.observe($(".join-card"));
  }
  // self-heal: ผัง/ตัวหนังสือ/ฟอนต์อาจ settle ภายหลัง → ค่อย ๆ ตรวจซ้ำ แล้ววัดใหม่ถ้าไม่ตรง
  setInterval(() => {
    const stage = $("#stage"), card = $(".join-card");
    if (!stage || !card || !document.body.contains(stage) || !document.body.contains(card)) return;
    const expected = Math.round(card.getBoundingClientRect().height);
    if (expected > 0 && Math.abs(parseFloat(stage.style.height) - expected) > 1) {
      syncStageToQrFrame();
    }
  }, 300);
  function syncFsUI() {
    const l = $("#cFullLabel");
    const on = fsActive();
    if (l) l.textContent = window.t(on ? "ออกจากเต็มจอ" : "เต็มจอ");
    if (on !== lastFsState) {
      lastFsState = on;
      report({ fullscreen: on });
    }
    syncStageToQrFrame();
  }
  async function setFullscreen(on) {
    try {
      if (on) {
        const el = document.documentElement;
        const req = el.requestFullscreen || el.webkitRequestFullscreen;
        if (!fsElement() && req) {
          try {
            const p = req.call(el);
            if (p && p.then) await p;
            document.body.classList.remove("immersive");
          } catch (_) {
            // เบราว์เซอร์ไม่ยอมเต็มจอระดับหน้า (เช่น ไม่มี gesture) — ใช้โหมดเต็มจอจำลอง
            document.body.classList.add("immersive");
          }
        } else if (!req) {
          // ไม่มี Fullscreen API ให้ใช้ (เช่น iOS Safari บางรุ่น) — ใช้โหมดเต็มจอจำลอง
          document.body.classList.add("immersive");
        }
      } else {
        document.body.classList.remove("immersive");
        const current = fsElement();
        if (current) {
          const exit = document.exitFullscreen || document.webkitExitFullscreen;
          if (exit) {
            try {
              const p = exit.call(document);
              if (p && p.then) await p;
            } catch (_) {}
          }
        }
      }
    } catch (_) {}
    syncFsUI();
  }
  function toggleFullscreen() { setFullscreen(!fsActive()); }
  function handleFsChange() {
    if (!fsElement()) document.body.classList.remove("immersive");
    syncFsUI();
  }
  document.addEventListener("fullscreenchange", handleFsChange);
  document.addEventListener("webkitfullscreenchange", handleFsChange);
  window.addEventListener("resize", () => syncFsUI());
  // ปุ่ม F11 ให้ผ่านระบบเต็มจอของปุ่มเรา (เบราว์เซอร์ที่ยอม) — สถานะและป้ายจึงตรงกันเสมอ
  document.addEventListener("keydown", (e) => {
    if (e.key === "F11") {
      e.preventDefault();
      toggleFullscreen();
    }
  });
  $("#cFull").onclick = () => toggleFullscreen();
  $("#cAccept").onclick = async () => {
    if (!S) return;
    const on = S.accepting === false;
    if (!on && !confirm(window.t("หยุดรับเพลงชั่วคราว? (คิวเดิมยังอยู่)"))) return;
    try {
      await post("/wm/host/accepting", { on });
      toast(on ? "เปิดรับเพลงแล้ว" : "หยุดรับเพลงแล้ว", "ok");
    } catch (_) {}
  };
  $("#cClear").onclick = async () => {
    if (!S || !S.queue.length) return;
    if (!confirm(window.t("ล้างคิวทั้งหมดใช่ไหม?"))) return;
    try {
      await post("/wm/host/clear");
      toast("ล้างคิวแล้ว", "ok");
    } catch (_) {}
  };
  $("#cClose").onclick = async () => {
    if (!confirm(window.t("ปิดห้อง") + " " + ROOM + "?")) return;
    selfClosing = true;
    store.set(selfClosedKey(), "1");
    try {
      await post("/wm/admin/close");
      toast("ปิดห้องแล้ว", "ok");
    } catch (_) {}
  };

  $("#queue").addEventListener("click", async (e) => {
    const mv = e.target.closest("[data-move]");
    const rm = e.target.closest("[data-remove]");
    try {
      if (mv) await post("/wm/host/move", { id: mv.dataset.id, to: mv.dataset.move });
      if (rm) await post("/wm/remove", { id: rm.dataset.remove });
    } catch (_) {}
  });

  // ---------------------------------------------------------------- //
  // เริ่มทำงาน
  // ---------------------------------------------------------------- //
  function start() {
    started = true;
    closed = false;
    loadYTApi();
    const url = joinUrl();
    const qr = "/wm/qr.svg?data=" + encodeURIComponent(url);
    $("#qrBig").src = qr;
    $("#qrSmall").src = qr;
    const ub = $("#urlBig");
    if (ub) ub.textContent = url;
    const us = $("#urlSmall");
    if (us) us.textContent = url;
    const kb = $("#keyBig");
    if (kb) kb.textContent = ROOM;
    const ks = $("#keySmall");
    if (ks) ks.textContent = ROOM;
    document.title = "WaterMusic";
    connect();
    ensurePlayer();
    syncStageToQrFrame();
    if (!isSecureContext && location.protocol !== "http:") {
      toast("เคล็ดลับ: ใช้ HTTPS เพื่อให้เล่นอัตโนมัติลื่น ๆ", "");
    }
  }

  if (pathKey === "") {
    openGate("");
  } else if (token) {
    verifySession();
  } else {
    openGate("");
    $("#pw").focus();
  }
})();
