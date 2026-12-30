/* WaterMusic — หน้าจอใหญ่: เครื่องเล่น YouTube (ซ้าย) + คิวสด (ขวา) */
(function () {
  const $ = (s) => document.querySelector(s);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  };

  const segs = location.pathname.split("/").filter(Boolean);
  const hostIdx = segs.indexOf("host");
  const pathKey = decodeURIComponent(hostIdx >= 0 && segs[hostIdx + 1] ? segs[hostIdx + 1] : "");
  let ROOM = pathKey;
  let hostSession = "";
  let S = null, es = null, closed = false, started = false;
  let claimPending = false;
  let hostSessionEstablished = false; // เคยยืนยันตัวเป็น host สำเร็จในรอบนี้ — ใช้จำแนก "โดนแย่ง" จาก "token โทรม"
  let volume = parseInt(store.get("wm.vol") || "100", 10) || 100;
  let lyricsEnabled = store.get("wm.lyrics") !== "0";
  let lyricsTrackId = null, lyricsRequestForId = null, lyricsData = null;
  let lyricsRetryTimer = null, lyricsRetryCount = 0, lyricsPending = false;
  let lastNowId = null, lastCmdSeq = null;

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
    const session = hostSession;
    const r = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, room: ROOM, role: "host", hostSession: session }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) {
      const status = j.code === "staff_required" ? 401 : r.status;
      const sessionGone = started && (status === 401 || status === 410 || j.code === "room_missing");
      if (sessionGone) handleHostSessionStatus(status, j.reason, session).catch(() => {});
      if (!quiet && !sessionGone && session === hostSession) toast(j.error || "เกิดข้อผิดพลาด", "err");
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
    $("#startOv").removeAttribute("inert");
    if (msg) gateError(msg);
  }

  async function claim(force) {
    if (claimPending || started) return;
    gateError("");
    const key = cleanName($("#pwKey").value);
    const password = $("#pw").value;
    if (!key) return gateError("ใส่ชื่อห้องก่อน");
    if (!password) return gateError("ใส่รหัสห้องก่อน (ถ้าเป็นห้องใหม่ ตั้งเองได้เลย)");
    claimPending = true;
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
      if (j.room !== ROOM) return (location.href = "/host/" + encodeURIComponent(j.room));
      hostSession = j.hostSession;
      lastCmdSeq = j.cmdSeq ?? null;
      closed = false;
      hostSessionEstablished = false;
      $("#pw").value = "";
      $("#startLabel").textContent = window.t("เปิดห้อง");
      $("#gateErr").textContent = "";
      if (j.created) toast("เปิดห้องแล้ว อย่าลืมรหัสห้องที่ตั้งไว้นะ", "ok");
      $("#startOv").setAttribute("inert", "");
      start();
    } catch (e) {
      gateError(e.message);
    } finally {
      claimPending = false;
    }
  }

  $("#gateForm").onsubmit = (e) => { e.preventDefault(); claim(false); };
  $("#takeBtn").onclick = (e) => { e.preventDefault(); claim(true); };

  async function verifySession() {
    try {
      const r = await fetch("/wm/host/check?room=" + encodeURIComponent(ROOM));
      const j = await r.json().catch(() => ({}));
      if (started || claimPending) return;
      if (r.ok && j.hostSession) {
        hostSession = j.hostSession;
        lastCmdSeq = j.cmdSeq ?? null;
        hostSessionEstablished = true;
        $("#startOv").setAttribute("inert", "");
        return start();
      }
      if (r.status === 410) return showClosed(j.reason);
    } catch (_) {}
    if (!started && !claimPending) {
      openGate("");
      $("#pw").focus();
    }
  }

  // ---------------------------------------------------------------- //
  // ข้อมูลสด
  // ---------------------------------------------------------------- //
  let reconnectTimer = null;
  let sessionCheckRunning = false;

  function scheduleReconnect(delay) {
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, delay);
  }

  async function checkHostSession() {
    if (sessionCheckRunning || closed || !started) return;
    sessionCheckRunning = true;
    const session = hostSession;
    try {
      const r = await fetch(
        "/wm/host/check?room=" + encodeURIComponent(ROOM) + "&hostSession=" + encodeURIComponent(session)
      );
      if ([401, 404, 410].includes(r.status)) {
        const j = await r.json().catch(() => ({}));
        await handleHostSessionStatus(r.status, j.reason, session);
      }
    } catch (_) {
      // เครือข่ายขัดข้องชั่วคราว: คงหน้าไว้และลอง SSE ใหม่
    } finally {
      sessionCheckRunning = false;
    }
  }

  async function handleHostSessionStatus(status, reason, session) {
    if (closed || hostSession !== session) return;
    if (status === 401 && hostSessionEstablished) {
      try {
        const r = await fetch("/wm/room?room=" + encodeURIComponent(ROOM));
        if (r.status === 404 || r.status === 410) {
          const j = await r.json().catch(() => ({}));
          status = r.status;
          reason = j.reason;
        }
      } catch (_) {}
    }
    if (closed || hostSession !== session) return;
    if (status === 404 || status === 410) {
      showClosed(status === 404 ? "missing" : reason);
    } else if (status === 401) {
      if (hostSessionEstablished) showTakeover();
      else showSessionExpired();
    }
  }

  function connect() {
    // The cookie authenticates; the generation ID only pins this tab to its claim.
    const url = "/wm/events?role=host&room=" + encodeURIComponent(ROOM) +
      "&hostSession=" + encodeURIComponent(hostSession);
    const source = new EventSource(url);
    es = source;
    source.addEventListener("state", (e) => {
      if (closed || es !== source) return;
      S = JSON.parse(e.data);
      if (S.closed) return showClosed(S.closed);
      hostSessionEstablished = true;
      if (playbackIntent && (playbackIntent.id !== S.now?.id ||
          playbackIntent.revision <= S.playback.revision)) {
        playbackIntent = null;
      }
      render();
      handleCmd();
      syncPlayer();
    });
    source.addEventListener("closed", (e) => {
      if (closed || es !== source) return;
      showClosed(JSON.parse(e.data).reason);
    });
    source.onerror = () => {
      if (es !== source) return;
      source.close();
      es = null;
      if (closed) return;
      scheduleReconnect(2500);
      checkHostSession();
    };
    fetch("/wm/room?" + new URLSearchParams({ room: ROOM, hostSession }))
      .then(async (r) => {
        const s = await r.json().catch(() => null);
        if (closed || es !== source) return;
        if (r.status === 404 || r.status === 410) {
          return showClosed(r.status === 404 ? "missing" : s?.reason);
        }
        if (r.ok && s && !S) {
          if (s.closed) return showClosed(s.closed);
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
    closeSongLimitDialog();
    window.cancelRoomConfirmation();
    releaseScreenWakeLock();
    clearTimeout(reconnectTimer);
    if (es) { try { es.close(); } catch (_) {} }
    es = null;
    hostSession = "";
    // หยุดเพลง + ล้าง player/คิว/QR ไม่ให้อะไรค้าง (เสียง/รายการ/โค้ดสแกน)
    try { if (playerReady && player && player.stopVideo) player.stopVideo(); } catch (_) {}
    restorePauseSound();
    try { if (player && player.destroy) player.destroy(); } catch (_) {}
    const plainFrame = document.querySelector("#stage iframe.plain");
    if (plainFrame) plainFrame.remove();
    const tapBtn = document.querySelector("#stage .tapplay");
    if (tapBtn) tapBtn.remove();
    player = null; playerReady = false; currentItemId = null;
    playbackIntent = null;
    resetPlaybackTracking();
    S = null;
    $("#queue").innerHTML = "";
    $("#qcount").textContent = "";
    $("#nowTitle").textContent = window.t("ยังไม่มีเพลง");
    $("#prog").style.width = "0";
    $("#pos").textContent = "0:00";
    $("#dur").textContent = "0:00";
    clearTimeout(banner._t);
    lastNowId = null;
    $("#banner").classList.add("hidden");
    ["#qrBig", "#qrSmall"].forEach((sel) => {
      const el = $(sel);
      if (el) { el.removeAttribute("src"); el.hidden = true; }
    });
    for (const id of ["#pinBig", "#pinSmall"]) {
      $(id).hidden = true;
      $(id + " strong").textContent = "";
    }
    ["#urlBig", "#urlSmall", "#keyBig", "#keySmall", "#guestCount"].forEach((sel) => {
      const el = $(sel);
      if (el) el.textContent = "";
    });
    $("#startOv").removeAttribute("inert");
    $("#pwKey").value = ROOM || cleanName($("#pwKey").value);
    $("#pw").value = "";
    gateError(msg);
    $("#startLabel").textContent = window.t(roomClosed ? "เปิดห้องใหม่" : "เปิดห้อง");
    $("#takeBtn").classList.add("hidden");
    document.title = "WaterMusic";
    $("#pw").focus();
  }

  function showClosed(reason) {
    if (closed) return;
    let msg = "ห้องนี้ถูกปิดแล้ว";
    if (reason === "timeout") msg = "ห้องนี้หมดอายุแล้ว เปิดห้องใหม่ด้วยชื่อเดิมได้เลย";
    else if (reason === "missing") msg = "";
    returnToGate(msg, true);
  }
  function showSessionExpired() {
    returnToGate("เซสชันหมดอายุ  ใส่รหัสห้องอีกครั้ง", false);
  }
  function showTakeover() {
    returnToGate("", false);
    $("#takeoverOv").removeAttribute("inert");
    const ok = $("#takeoverOk");
    if (ok) ok.focus();
  }
  function dismissTakeover() {
    $("#takeoverOv").setAttribute("inert", "");
    $("#pw").focus();
  }
  $("#takeoverOk").addEventListener("click", dismissTakeover);

  // ---------------------------------------------------------------- //
  // แสดงผล
  // ---------------------------------------------------------------- //
  function songRow(it, extra, num) {
    return `<div class="song">
      ${num !== undefined && num !== "" ? `<div class="num">${num}</div>` : ""}
      <img src="${esc(it.thumb)}" alt="" loading="lazy">
      <div class="meta"><div class="title">${esc(it.title)}</div>
        <div class="sub">${esc(it.author)}${it.duration != null ? '<span class="sep"></span>' + fmt(it.duration) : ""}</div>
        ${it.nickname ? `<div class="sub by">${window.t("เพิ่มโดย:")} <bdi translate="no">${esc(it.nickname)}</bdi></div>` : ""}
      </div>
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
    updateLyricsTrack(now);
    $("#idle").classList.toggle("hidden", !!now);
    $("#nowTitle").innerHTML = now ? esc(now.title) : window.t("ยังไม่มีเพลง");
    document.title = "WaterMusic";

    renderPlayButton();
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

    const nowId = now?.id ?? null;
    if (nowId !== lastNowId) {
      lastNowId = nowId;
      if (now) banner("กำลังเล่น", now.title || "");
      else dismissBanner();
    }

    if (window.translatePage) window.translatePage();
    syncStageToQrFrame();
    tick();
  }

  function banner(t, b) {
    clearTimeout(banner._t);
    $("#bT").textContent = window.t(t);
    $("#bB").textContent = b;
    $("#banner").classList.remove("hidden", "dismiss");
    banner._t = setTimeout(dismissBanner, 5200);
  }

  function updateLyricsToggle() {
    const button = $("#lyricsToggle");
    if (!button) return;
    button.setAttribute("aria-pressed", String(lyricsEnabled));
    button.title = window.t(lyricsEnabled ? "ปิดเนื้อเพลง" : "เปิดเนื้อเพลง");
    button.classList.toggle("on", lyricsEnabled);
  }

  function updateLyricsTrack(track) {
    const id = track?.id || null;
    if (id === lyricsTrackId) return;
    clearTimeout(lyricsRetryTimer);
    lyricsRetryTimer = null;
    lyricsRetryCount = 0;
    lyricsPending = false;
    lyricsTrackId = id;
    lyricsRequestForId = null;
    lyricsData = null;
    renderLyricsAt(0);
    if (id && lyricsEnabled) requestLyrics(track);
  }

  async function requestLyrics(track) {
    if (!track?.id || !lyricsEnabled || lyricsRequestForId === track.id) return;
    const id = track.id;
    lyricsRequestForId = id;
    renderLyricsAt(0);
    try {
      const query = new URLSearchParams({ room: ROOM, hostSession });
      const response = await fetch("/wm/lyrics?" + query);
      if (!response.ok) throw new Error("lyrics lookup failed");
      const data = await response.json();
      if (lyricsTrackId !== id) return;
      lyricsData = Array.isArray(data.lines) && data.lines.length ? data : null;
      const pending = !lyricsData && data.lookup?.reason === "sources_timed_out" && Number(data.lookup?.pending) > 0;
      lyricsPending = pending && lyricsRetryCount < 8;
      if (lyricsPending && !lyricsRetryTimer) {
        lyricsRetryCount += 1;
        lyricsRetryTimer = setTimeout(() => {
          lyricsRetryTimer = null;
          if (lyricsTrackId === id && lyricsEnabled) requestLyrics(track);
        }, 1600);
      }
    } catch (_) {
      if (lyricsTrackId === id) {
        lyricsData = null;
        lyricsPending = false;
      }
    } finally {
      if (lyricsRequestForId === id) lyricsRequestForId = null;
      if (lyricsTrackId === id) renderLyricsAt(currentPosition());
    }
  }

  function renderLyricsAt(position) {
    const overlay = $("#lyricsOverlay");
    if (!overlay) return;
    const active = lyricsEnabled && !!S?.now;
    overlay.classList.toggle("hidden", !active);
    const line = $("#lyricsLine");
    const credit = $("#lyricsCredit");
    const submitter = $("#lyricsSubmitterCredit");
    if (!active) {
      line.textContent = "";
      credit.classList.add("hidden");
      submitter.classList.add("hidden");
      return;
    }
    if (!lyricsData) {
      line.textContent = window.t(lyricsRequestForId || lyricsPending ? "กำลังหาเนื้อเพลง…" : "ไม่พบเนื้อเพลงที่ซิงก์กับคลิปนี้");
      credit.classList.add("hidden");
      submitter.classList.add("hidden");
      return;
    }
    const lines = lyricsData.lines;
    const timed = lines.some((item) => item.time != null && Number.isFinite(Number(item.time)));
    let index = timed ? -1 : 0;
    if (timed) {
      for (let i = 0; i < lines.length; i++) {
        if (Number(lines[i].time) <= position) index = i;
        else break;
      }
    }
    line.textContent = index >= 0 ? lines[index].text : "";
    const url = /^https:\/\//i.test(lyricsData.sourceUrl || "") ? lyricsData.sourceUrl : "";
    credit.classList.toggle("hidden", !url);
    if (url) {
      credit.href = url;
      credit.textContent = lyricsData.source === "Unison"
        ? "Lyrics from Unison" : window.t("เนื้อเพลงจาก") + " " + (lyricsData.source || "Lyrics");
    }
    submitter.replaceChildren();
    submitter.classList.toggle("hidden", !lyricsData.submitter);
    if (lyricsData.submitter) {
      submitter.append(document.createTextNode(" · "));
      const submitterUrl = /^https:\/\//i.test(lyricsData.submitterUrl || "") ? lyricsData.submitterUrl : "";
      if (submitterUrl) {
        const link = document.createElement("a");
        link.href = submitterUrl;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = lyricsData.submitter;
        submitter.append(link);
      } else {
        submitter.append(document.createTextNode(lyricsData.submitter));
      }
    }
  }

  $("#lyricsToggle").addEventListener("click", () => {
    lyricsEnabled = !lyricsEnabled;
    store.set("wm.lyrics", lyricsEnabled ? "1" : "0");
    if (!lyricsEnabled) {
      clearTimeout(lyricsRetryTimer);
      lyricsRetryTimer = null;
      lyricsPending = false;
    }
    updateLyricsToggle();
    if (lyricsEnabled && S?.now && !lyricsData) requestLyrics(S.now);
    renderLyricsAt(currentPosition());
  });
  updateLyricsToggle();

  function dismissBanner() {
    clearTimeout(banner._t);
    $("#banner").classList.add("dismiss");
  }

  function tick() {
    if (!S || !S.now) {
      $("#prog").style.width = "0";
      $("#pos").textContent = "0:00";
      $("#dur").textContent = "0:00";
      renderLyricsAt(0);
      return;
    }
    const pb = S.playback;
    const playing = wantsPlayback();
    const running = pb.playing && S.hostActive !== false;
    let pos = 0;
    if (!playing) {
      pos = playbackIntent?.pos ?? pb.pos;
    } else if (currentPlayerReady()) {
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
    renderLyricsAt(pos);
  }
  setInterval(tick, 1000);

  // ---------------------------------------------------------------- //
  // เครื่องเล่น YouTube (ฝั่งซ้าย)
  // ---------------------------------------------------------------- //
  let player = null, playerReady = false, ytReady = false, currentItemId = null;
  let apiRequested = false, apiRequestedAt = 0, fbTimer = null, plainStart = 0;
  let skipToastAt = 0, lastSkipSeen = 0, stuckSince = 0, errRetries = 0, endedNudgeAt = 0;
  let playbackIntent = null, hasPlayed = false, awaitingPause = false;
  let mutedForPause = false, plainOffset = 0;
  let lastPosSent = 0, lastPosSentAt = 0;
  const appleDevice = /\b(?:iPhone|iPad|iPod|Macintosh)\b/.test(navigator.userAgent);

  function wantsPlayback() {
    return !!S?.now && (playbackIntent?.playing ?? S.playback.requestedPlaying ?? S.playback.playing);
  }

  function playbackRevision() {
    return playbackIntent?.revision ?? S?.playback.revision ?? 0;
  }

  function renderPlayButton() {
    const playing = wantsPlayback();
    const label = $("#cPlayLabel");
    if (label) label.textContent = window.t(playing ? "หยุด" : "เล่น");
    const icon = $("#cPlay use");
    if (icon) icon.setAttribute("href", playing ? "#i-pause" : "#i-play");
  }

  function reportPlayback(body) {
    return report({ ...body, id: S.now.id, revision: playbackRevision() });
  }

  function sendPlaybackIntent() {
    const intent = playbackIntent;
    if (!intent || intent.sending) return;
    const { id, revision, playing, pos } = intent;
    intent.sending = true;
    report({ id, revision, playing, pos }).finally(() => { intent.sending = false; });
  }

  function requestPlayback(playing, pos) {
    playbackIntent = { id: S.now.id, revision: playbackRevision() + 1, playing, pos };
    lastPosSent = pos;
    lastPosSentAt = Date.now();
    stuckSince = 0;
    renderPlayButton();
    sendPlaybackIntent();
  }

  function currentPlayerReady() {
    return playerReady && player && currentItemId === S?.now?.id;
  }

  function resetPlaybackTracking() {
    hasPlayed = false;
    awaitingPause = false;
    lastPosSentAt = 0;
    stuckSince = 0;
    errRetries = 0;
    endedNudgeAt = 0;
  }

  function waitingToPlay() {
    const st = player.getPlayerState();
    return st === YT.PlayerState.UNSTARTED || st === YT.PlayerState.CUED ||
      (st === YT.PlayerState.PAUSED && !hasPlayed);
  }

  function retryWhilePlaying(fn, delay) {
    const activePlayer = player;
    const itemId = currentItemId;
    const revision = playbackRevision();
    setTimeout(() => {
      if (player === activePlayer && currentItemId === itemId && S?.now?.id === itemId &&
          playbackRevision() === revision && wantsPlayback()) fn();
    }, delay);
  }

  function currentPosition() {
    if (currentPlayerReady()) {
      try { return player.getCurrentTime() || 0; } catch (_) {}
    }
    if (player?.plain && currentItemId === S?.now?.id) {
      return plainOffset + (Date.now() - plainStart) / 1000;
    }
    return playbackIntent?.pos ?? S?.playback.pos ?? 0;
  }

  function startPosition() {
    const pb = S.playback;
    const elapsed = !playbackIntent && pb.playing && pb.at ? Math.max(0, Date.now() / 1000 - pb.at) : 0;
    return Math.max(0, Math.floor((playbackIntent?.pos ?? pb.pos ?? 0) + elapsed));
  }

  function muteForPause() {
    if (!appleDevice || mutedForPause) return;
    try {
      if (!player.isMuted()) {
        player.mute();
        mutedForPause = true;
      }
    } catch (_) {}
  }

  function restorePauseSound() {
    if (!mutedForPause) return;
    try { player.unMute(); } catch (_) {}
    mutedForPause = false;
  }

  function pausePlayer() {
    muteForPause();
    try { player.pauseVideo(); } catch (_) { awaitingPause = false; }
  }

  function removeTapToPlay() {
    $("#stage .tapplay")?.remove();
  }

  // Safari/iPad (และบางเบราว์เซอร์) บังคับต้องมี user gesture ก่อนเล่นเสียง
  // — แตะ/คลิก/พิมพ์อะไรก็ได้ ปลดล็อกเล่นทันทีถ้ายังค้างอยู่ (คงไว้ถาวร ไม่โดน gesture ที่ไม่เกี่ยวข้องกินไป)
  function unlockPlaybackOnce(e) {
    if (!wantsPlayback() || !currentPlayerReady() || e.target?.closest?.("#cPlay, .tapplay")) return;
    try {
      if (waitingToPlay()) player.playVideo();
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
      if (!playerReady && !player && wantsPlayback()) {
        mountPlainEmbed();
        toast("ใช้ตัวเล่นแบบง่าย ควบคุมด้วยปุ่มของ YouTube เอง", "");
      }
    }, 5000);
  }

  function mountPlainEmbed() {
    const stage = $("#stage");
    if (!stage || !wantsPlayback() || stage.querySelector("iframe.plain")) return;
    const frame = document.createElement("iframe");
    frame.className = "plain";
    plainOffset = startPosition();
    frame.src = "https://www.youtube.com/embed/" + encodeURIComponent(S.now.videoId) +
      "?rel=0&playsinline=1&autoplay=1&cc_load_policy=0&start=" + plainOffset;
    frame.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
    frame.allowFullscreen = true;
    stage.insertBefore(frame, $("#idle"));
    player = { plain: true };
    currentItemId = S.now.id;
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
      if (wantsPlayback() && currentPlayerReady()) resumePlayback();
      btn.remove();
    };
    stage.appendChild(btn);
  }

  function ensurePlayer() {
    if (player || !S || !S.now) return;
    if (!ytReady) {
      loadYTApi();
      if (apiRequestedAt && Date.now() - apiRequestedAt > 5000) {
        mountPlainEmbed();
      }
      return;
    }
    const startSec = startPosition();
    const autoplay = wantsPlayback();
    currentItemId = S.now.id;
    player = new YT.Player("player", {
      width: "100%",
      height: "100%",
      videoId: S.now.videoId,
      playerVars: {
        rel: 0, playsinline: 1, modestbranding: 1, cc_load_policy: 0, origin: location.origin,
        autoplay: autoplay ? 1 : 0,
        ...(startSec > 0 ? { start: startSec } : {}),
      },
      attributes: { allow: "autoplay" },
      events: {
        onReady: (e) => {
          if (e.target !== player) return;
          try {
            playerReady = true;
            killCaptions();
            player.setVolume(volume);
            // เผื่อบางเบราว์เซอร์ต้องการให้ iframe มี allow="autoplay" ชัด ๆ (Safari/iPad) เพิ่มเองอีกครั้ง
            try {
              const frame = $("#stage iframe.plain") || $("#stage") && $("#stage").querySelector("iframe");
              if (frame) frame.setAttribute("allow", "autoplay");
            } catch (_) {}
            if (!currentPlayerReady()) return syncPlayer();
            if (!wantsPlayback()) {
              if (autoplay) {
                awaitingPause = player.getPlayerState() !== YT.PlayerState.PAUSED;
                pausePlayer();
              }
              return;
            }
            player.playVideo();
            // ถ้าบราวเซอร์บล็อกเล่นอัตโนมัติ ให้ปุ่มกดเล่นแทน (ครอบคลุม UNSTARTED/CUED ไม่ใช่แค่ PAUSED)
            retryWhilePlaying(() => {
              try {
                if (waitingToPlay()) tapToPlay();
              } catch (_) {}
            }, 1800);
          } catch (_) {}
        },
        onStateChange: (e) => {
          if (e.target !== player || !currentPlayerReady()) return;
          if (e.data === YT.PlayerState.ENDED) {
            if (hasPlayed && wantsPlayback()) {
              hasPlayed = false;
              endedNudgeAt = Date.now();
              reportPlayback({ ended: true });
            }
          } else if (e.data === YT.PlayerState.PLAYING) {
            if (!wantsPlayback()) {
              if (awaitingPause) {
                pausePlayer();
                return;
              }
              requestPlayback(true, currentPosition()); // Play from YouTube's own controls.
            }
            restorePauseSound();
            hasPlayed = true;
            errRetries = 0;
            killCaptions();
            reportPlayback({ pos: currentPosition() });
            removeTapToPlay();
          } else if (e.data === YT.PlayerState.PAUSED) {
            awaitingPause = false;
            // Treat a pause after real playback as a control, including YouTube's own button.
            if (wantsPlayback() && hasPlayed) {
              muteForPause();
              requestPlayback(false, currentPosition());
              removeTapToPlay();
            }
          }
        },
        onError: (e) => {
          if (e.target !== player || currentItemId !== S?.now?.id || !wantsPlayback()) return;
          // เล่นไม่ได้ — หน่วง 1s แล้วโหลดคลิปใหม่ รวม 3 ครั้ง ก่อนข้ามพร้อมแจ้ง (failed)
          errRetries += 1;
          if (errRetries <= 3) {
            retryWhilePlaying(() => {
              try {
                hasPlayed = false;
                killCaptions();
                player.loadVideoById(S.now.videoId);
              } catch (_) {}
            }, 1000);
            return;
          }
          errRetries = 0;
          skipToastAt = Date.now();
          toast("ไม่สามารถเล่นวีดีโอได้", "err");
          reportPlayback({ ended: true, error: true });
        },
      },
    });
  }

  function syncPlayer() {
    const now = S?.now;
    const nowId = now?.id ?? null;
    if (player?.plain && (currentItemId !== nowId || !wantsPlayback())) {
      $("#stage iframe.plain")?.remove();
      player = null;
      currentItemId = null;
    }
    ensurePlayer();
    if (!playerReady || !player || !S) return;
    try {
      if (nowId !== currentItemId) {
        currentItemId = nowId;
        resetPlaybackTracking();
        removeTapToPlay();
        if (!nowId) {
          player.stopVideo();
          restorePauseSound();
          return;
        }
        if (wantsPlayback()) {
          restorePauseSound();
          player.loadVideoById(now.videoId);
          setTimeout(killCaptions, 500);
          // loadVideoById พยายามเล่นเองอยู่แล้ว แต่ถ้าโดนบล็อก ให้สั่งซ้ำอีกครั้ง
          retryWhilePlaying(() => {
            try { if (waitingToPlay()) player.playVideo(); } catch (_) {}
          }, 700);
        } else {
          pausePlayer();
          player.cueVideoById(now.videoId, startPosition());
          setTimeout(killCaptions, 500);
        }
        return;
      }
      if (!nowId) return;
      if (wantsPlayback()) {
        if (waitingToPlay()) player.playVideo();
      } else if (!awaitingPause) {
        const st = player.getPlayerState();
        if (st === YT.PlayerState.PLAYING || st === YT.PlayerState.BUFFERING) {
          awaitingPause = true;
          pausePlayer();
        }
      }
    } catch (_) {}
  }

  // Report time independently of play/pause, which is sent only on a control change.
  setInterval(() => {
    if (!S || !S.now) return;
    sendPlaybackIntent();
    if (player?.plain && currentItemId === S.now.id) {
      // ตัวเล่นแบบง่ายอ่านเวลาไม่ได้ — ไล่เวลาโดยประมาณ
      if (wantsPlayback()) reportPlayback({ pos: currentPosition() });
      return;
    }
    if (!currentPlayerReady()) return;
    syncVolumeFromPlayer();   // ตามค่าเสียงที่ผู้ใช้ปรับจาก YouTube ให้ทัน
    try {
      const st = player.getPlayerState();
      const playing = st === YT.PlayerState.PLAYING || (hasPlayed && st === YT.PlayerState.BUFFERING);
      const paused = st === YT.PlayerState.PAUSED;
      if (wantsPlayback() ? !playing : !paused) return;
      if (paused) awaitingPause = false;
      const t = player.getCurrentTime() || 0;
      reportPlayback({
        pos: t,
        dur: player.getDuration() || 0,
      });
      lastPosSent = t;
      lastPosSentAt = Date.now();
    } catch (_) {}
  }, 3000);

  // ลาก/seek วิดีโอ = เวลากระโดด — แจ้งทุกจอทันที ไม่ต้องรอรอบรายงาน
  setInterval(() => {
    if (!currentPlayerReady() || !lastPosSentAt || awaitingPause) return;
    try {
      const t = player.getCurrentTime() || 0;
      const expected = lastPosSent + (wantsPlayback() ? (Date.now() - lastPosSentAt) / 1000 : 0);
      if (Math.abs(t - expected) > 2.2) {
        reportPlayback({ pos: t, dur: player.getDuration() || 0 });
        lastPosSent = t;
        lastPosSentAt = Date.now();
      }
    } catch (_) {}
  }, 1000);

  // เล่นอัตโนมัติ: บราวเซอร์ทีวีมักบล็อก autoplay ของเพลงใหม่ — คอยสั่งเล่นซ้ำจนกว่าจะติด
  setInterval(() => {
    if (!wantsPlayback() || !currentPlayerReady()) { stuckSince = 0; return; }
    try {
      if (!waitingToPlay()) { stuckSince = 0; return; }
      player.playVideo();
      // ค้างนานเกิน 5 วิ = โหลดไม่เข้าจริง ๆ ให้ยิงคลิปเดิมใหม่ทั้งคลิป
      if (!stuckSince) stuckSince = Date.now();
      else if (Date.now() - stuckSince > 5000) {
        stuckSince = 0;
        hasPlayed = false;
        killCaptions();
        try { player.loadVideoById(S.now.videoId); } catch (_) {}
        banner("กำลังลองเล่นอีกครั้ง", S.now.title || "");
        return;
      }
      // ถ้ายังไม่เล่นอีกใน 1.4 วิ = ถูกบล็อกแน่ ๆ ให้ปุ่มแตะเล่นแทน (ครอบคลุม UNSTARTED/CUED ด้วย)
      retryWhilePlaying(() => {
        try {
          if (waitingToPlay()) tapToPlay();
        } catch (_) {}
      }, 1400);
    } catch (_) {}
  }, 2500);

  // เผื่อรายงาน "เพลงจบ" รอบแรกลอยหาย — ถ้าเครื่องเล่นค้างที่ ENDED นานผิดปกติ
  // แต่ระบบยังไม่ไปเพลงถัดไป ให้แจ้งซ้ำ (จำกัดความถี่ครั้งละ 3 วินาที)
  setInterval(() => {
    if (!wantsPlayback() || !currentPlayerReady()) return;
    try {
      const st = player.getPlayerState();
      if (st !== YT.PlayerState.ENDED) { endedNudgeAt = 0; return; }
      if (!hasPlayed && !endedNudgeAt) return;
      if (endedNudgeAt && Date.now() - endedNudgeAt < 3000) return;
      endedNudgeAt = Date.now();
      reportPlayback({ ended: true });
    } catch (_) {}
  }, 1500);

  // ---- เสียง ----
  // ปุ่ม +/- ของแอปต้องเริ่มจาก "ระดับเสียงจริงของ YouTube" เสมอ เพราะผู้ใช้อาจปรับเสียง
  // หรือกด mute จากตัวควบคุมของ YouTube เอง ค่าที่แอปจำไว้จึงใช้เป็นฐานไม่ได้
  function apiPlayer() {
    return player && typeof player.getVolume === "function" ? player : null;
  }

  function clampVolume(value) {
    return Math.max(0, Math.min(100, Math.round(Number(value) || 0)));
  }

  function syncVolumeFromPlayer() {
    const yt = apiPlayer();
    if (!yt) return volume;
    try {
      if (yt.isMuted()) return volume;   // getVolume() คืน 0 ระหว่าง mute — คงค่าเดิมไว้เป็นฐาน
      const actual = Number(yt.getVolume());
      if (Number.isFinite(actual)) {
        volume = clampVolume(actual);
        store.set("wm.vol", String(volume));
      }
    } catch (_) {}
    return volume;
  }

  function setVolume(value) {
    volume = clampVolume(value);
    store.set("wm.vol", String(volume));
    const yt = apiPlayer();
    if (yt) {
      try {
        if (volume > 0 && yt.isMuted() && !mutedForPause) yt.unMute();
        yt.setVolume(volume);
      } catch (_) {}
    }
    toast(window.t("ความดัง") + " " + volume + "%");
  }

  function adjustVolume(delta) {
    setVolume(syncVolumeFromPlayer() + delta);
  }

  function togglePlay() {
    if (!S?.now) return;
    if (!wantsPlayback()) return resumePlayback();
    const pos = currentPosition();
    if (currentPlayerReady()) {
      try {
        awaitingPause = player.getPlayerState() !== YT.PlayerState.PAUSED || !hasPlayed;
        pausePlayer();
      } catch (_) {}
    }
    requestPlayback(false, pos);
    removeTapToPlay();
    if (player?.plain) syncPlayer();
  }

  function resumePlayback(fromStart = false) {
    requestPlayback(true, fromStart ? 0 : currentPosition());
    if (!currentPlayerReady()) return syncPlayer();
    hasPlayed = false;
    awaitingPause = false;
    try {
      if (fromStart) player.seekTo(0, true);
      restorePauseSound();
      player.playVideo();
    } catch (_) {}
  }

  function restart() {
    if (!currentPlayerReady()) return;
    resumePlayback(true);
    toast("เริ่มใหม่ตั้งแต่ต้น", "ok");
  }

  function handleCmd() {
    if (!S || !S.cmd || started !== true) return;
    if (lastCmdSeq === null) {
      lastCmdSeq = S.cmd.seq;
      return;
    }
    if (S.cmd.seq <= lastCmdSeq) return;
    lastCmdSeq = S.cmd.seq;
    const a = S.cmd.action;
    if (a === "toggle") togglePlay();
    else if (a === "restart") restart();
    else if (a === "volup") adjustVolume(10);
    else if (a === "voldown") adjustVolume(-10);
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
  $("#cVolUp").onclick = () => adjustVolume(10);
  $("#cVolDown").onclick = () => adjustVolume(-10);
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
    } else if (e.key === "Escape" && !$("#takeoverOv").hasAttribute("inert")) {
      dismissTakeover();
    }
  });
  $("#cFull").onclick = () => toggleFullscreen();
  $("#cAccept").onclick = async () => {
    if (!S) return;
    const session = hostSession;
    const on = S.accepting === false;
    if (!on && !(await window.confirmRoomAction("หยุดรับเพลงชั่วคราว? (คิวเดิมยังอยู่)"))) return;
    if (hostSession !== session) return;
    try {
      await post("/wm/host/accepting", { on });
      toast(on ? "เปิดรับเพลงแล้ว" : "หยุดรับเพลงแล้ว", "ok");
    } catch (_) {}
  };
  const closeSongLimitDialog = window.bindSongLimitDialog(
    $("#cSongLimit"),
    () => S,
    (limit) => post("/wm/host/song-limit", { limit }, true),
    toast
  );
  $("#cClear").onclick = async () => {
    if (!S || !S.queue.length) return;
    const session = hostSession;
    if (!(await window.confirmRoomAction("ล้างคิวทั้งหมดใช่ไหม?")) || hostSession !== session) return;
    try {
      await post("/wm/host/clear");
      toast("ล้างคิวแล้ว", "ok");
    } catch (_) {}
  };
  $("#cClose").onclick = async () => {
    const session = hostSession;
    if (!session || !(await window.confirmRoomAction(`${window.t("ปิดห้อง")} ${ROOM}?`)) ||
        hostSession !== session) return;
    try {
      await post("/wm/admin/close");
      if (hostSession === session) showClosed("admin");
      if (closed) toast("ปิดห้องแล้ว", "ok");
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

  // เปิดจอค้างอัตโนมัติขณะที่จอใหญ่ของห้องอยู่เบื้องหน้า
  let screenWakeLockRequest = null;

  function requestScreenWakeLock() {
    if (!started || document.visibilityState !== "visible" || screenWakeLockRequest || !navigator.wakeLock) return;
    const request = navigator.wakeLock.request("screen");
    screenWakeLockRequest = request;
    const clearRequest = () => {
      if (screenWakeLockRequest === request) screenWakeLockRequest = null;
    };
    request.then((lock) => {
      if (lock.released) clearRequest();
      else lock.addEventListener("release", clearRequest, { once: true });
    }).catch(clearRequest);
  }

  function releaseScreenWakeLock() {
    const request = screenWakeLockRequest;
    if (!request) return;
    screenWakeLockRequest = null;
    request.then((lock) => lock.release()).catch(() => {});
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") requestScreenWakeLock();
    else releaseScreenWakeLock();
  });
  window.addEventListener("pageshow", requestScreenWakeLock);
  window.addEventListener("pagehide", releaseScreenWakeLock);

  // ---------------------------------------------------------------- //
  // เริ่มทำงาน
  // ---------------------------------------------------------------- //
  async function loadGuestInvite(session, retry = true) {
    if (closed || hostSession !== session) return;
    try {
      const { pin, qr } = await post("/wm/host/invite", {}, true);
      if (closed || hostSession !== session) return;
      if (!pin || !qr) throw new Error();
      for (const size of ["Big", "Small"]) {
        const image = $("#qr" + size);
        image.src = "data:image/svg+xml;base64," + qr;
        image.hidden = false;
        $("#pin" + size + " strong").textContent = pin;
        $("#pin" + size).hidden = false;
      }
    } catch (_) {
      if (closed || hostSession !== session) return;
      if (retry) setTimeout(() => loadGuestInvite(session, false), 1500);
      else toast("โหลดรหัสเข้าห้องไม่สำเร็จ", "err");
    }
  }

  function start() {
    started = true;
    closed = false;
    requestScreenWakeLock();
    loadYTApi();
    const url = joinUrl();
    loadGuestInvite(hostSession);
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
  } else {
    verifySession();
  }
})();
