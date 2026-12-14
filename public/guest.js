/* WaterMusic — หน้าผู้ฟัง: เพิ่มเพลงเข้าคิว */
(function () {
  const $ = (s) => document.querySelector(s);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  };

  const segs = location.pathname.split("/").filter(Boolean);
  const roomIdx = segs.indexOf("r");
  const ROOM = decodeURIComponent(roomIdx >= 0 && segs[roomIdx + 1] ? segs[roomIdx + 1] : "");
  let invite = new URLSearchParams(location.hash.slice(1)).get("invite") || "";
  let nickname = "";
  let S = null;
  let adminToken = store.get("wm.admin." + ROOM) || "";
  let closed = false, leaving = false;

  function clearInvite() {
    if (!invite) return;
    invite = "";
    history.replaceState(null, "", location.pathname + location.search);
  }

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
    if (closed) return;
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

  async function api(path, body) {
    const opts = body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : {};
    const r = await fetch(path, opts);
    const j = await r.json().catch(() => ({}));
    if (r.status === 410) {
      showClosed(j.reason);
      throw new Error(j.error || "ห้องถูกปิดแล้ว");
    }
    if (!r.ok) {
      const msg = j.error || "เกิดข้อผิดพลาด";
      if (j.code === "join_required") {
        showAccess(msg);
      } else if ((r.status === 401 || (r.status === 403 && msg.includes("เฉพาะ"))) && adminToken) {
        // สิทธิ์หมดอายุ (host เปลี่ยนรหัส/เปิดห้องใหม่) — เครื่องนี้เคยคุม จึงแจ้งเฉพาะที่นี่
        setAdmin("");
        toast("สิทธิ์ผู้ดูแลหมดอายุ", "err");
      }
      const error = new Error(msg);
      error.code = j.code;
      throw error;
    }
    return j;
  }
  const cmd = (body) => api("/wm/host/cmd", Object.assign({ room: ROOM, token: adminToken }, body));

  // ---------------------------------------------------------------- //
  // เพิ่มเพลง
  // ---------------------------------------------------------------- //
  const looksLikeLink = (s) => /youtu\.?be|youtube\.com|^[\w-]{11}$/.test(s);

  async function add(payload) {
    try {
      if (S && S.accepting === false && !adminToken) {
        toast("ห้องปิดรับเพลงชั่วคราว", "err");
        return;
      }
      await api("/wm/add", Object.assign({ room: ROOM, token: adminToken }, payload));
      toast("เพิ่มเพลงแล้ว", "ok");
      $("#q").value = "";
      $("#results").innerHTML = "";
    } catch (e) {
      toast(e.message, "err");
    }
  }

  $("#shootForm").onsubmit = async (e) => {
    e.preventDefault();
    const q = $("#q").value.trim();
    if (!q) return;
    if (looksLikeLink(q)) return add({ url: q });
    $("#shootBtn").disabled = true;
    $("#results").innerHTML = `<div class="muted" style="padding:14px 4px">${window.t("กำลังค้นใน YouTube…")}</div>`;
    if (window.translatePage) window.translatePage();
    try {
      const { results } = await api("/wm/search?q=" + encodeURIComponent(q));
      $("#results").innerHTML = results.length
        ? results.map((r) => `
          <div class="song" data-id="${esc(r.videoId)}" data-title="${esc(r.title)}" data-author="${esc(r.author)}" data-dur="${r.duration || ""}" data-thumb="${esc(r.thumb || "")}">
            <img class="${r.art ? "art" : ""}" src="${esc(r.art || r.thumb)}" alt="" loading="lazy">
            <div class="meta"><div class="title">${esc(r.title)}</div>
              <div class="sub">${[r.author, r.duration ? fmt(r.duration) : ""].filter(Boolean).map(esc).join('<span class="sep"></span>')}</div></div>
            <div class="add"><svg class="ic"><use href="#i-plus"></use></svg>เพิ่ม</div>
          </div>`).join("")
        : '<div class="muted" style="padding:14px 4px">ไม่เจอเพลง ลองชื่ออื่นดูนะ</div>';
      if (window.translatePage) window.translatePage();
    } catch (err) {
      $("#results").innerHTML = "";
      toast(err.message, "err");
    }
    $("#shootBtn").disabled = false;
  };

  $("#results").onclick = (e) => {
    const addBtn = e.target.closest(".add");
    if (!addBtn) return;
    const row = e.target.closest(".song");
    if (row) {
      add({
        videoId: row.dataset.id,
        title: row.dataset.title,
        author: row.dataset.author,
        duration: row.dataset.dur,
        thumb: row.dataset.thumb,
      });
    }
  };

  // ---------------------------------------------------------------- //
  // แสดงผล
  // ---------------------------------------------------------------- //
  function songRow(it, extra, num) {
    return `<div class="song ${it.mine ? "mine" : ""}">
      ${num !== undefined && num !== "" ? `<div class="num">${num}</div>` : ""}
      <img src="${esc(it.thumb)}" alt="" loading="lazy">
      <div class="meta"><div class="title">${esc(it.title)}</div>
        <div class="sub">${it.mine ? '<span class="by">ของคุณ</span><span class="sep"></span>' : ""}${esc(it.author)}${it.duration != null ? '<span class="sep"></span>' + fmt(it.duration) : ""}</div>
        ${it.nickname ? `<div class="sub by">${window.t("เพิ่มโดย:")} <bdi translate="no">${esc(it.nickname)}</bdi></div>` : ""}
      </div>
      ${extra || ""}</div>`;
  }

  let lastSkipSeen = 0;
  let lastNowKey = null;

  // อัปเดตเฉพาะข้อความสถานะ "กำลังเล่น / หยุดอยู่" (ไม่แตะลูบาร์/โครงสร้างเดิม)
  function updatePlayStateText() {
    const sp = $("#playStateText");
    if (!sp || !S) return;
    sp.innerHTML = `${window.t(S.playback.playing ? "กำลังเล่น" : "หยุดอยู่")}${
      S.hostActive ? "" : '<span class="sep"></span>' + window.t("ยังไม่มีจอใหญ่")
    }`;
  }

  // สร้าง/แทนที่ส่วน "กำลังเล่น" เฉพาะตอนจำเป็น — ไม่งั้น `<i id="prog">` ถูกทำลายแล้วบาร์กระชากทุกครั้งที่ state เด้ง
  function renderNowBlock() {
    const el = $("#now");
    if (!el || !S) return;
    const isStaff = !!adminToken;
    const hasSong = !!S.now;
    const key = hasSong
      ? `song|${S.now.id}|${S.now.mine ? 1 : 0}|${isStaff ? 1 : 0}`
      : `empty|${S.hostActive ? 1 : 0}`;
    if (lastNowKey === key && el.firstElementChild) {
      updatePlayStateText();
      return;
    }
    lastNowKey = key;
    if (hasSong) {
      el.innerHTML = `<div class="now">
          ${songRow(S.now, S.now.mine || isStaff
            ? `<div class="tools"><button class="btn small ghost" data-skip="${esc(S.now.id)}"><svg class="ic solid"><use href="#i-skip"></use></svg>ข้าม</button></div>`
            : "")}
          <div class="bar"><i id="prog"></i></div>
          <div class="row muted"><span id="pos"></span><span id="playStateText">${window.t(S.playback.playing ? "กำลังเล่น" : "หยุดอยู่")}${S.hostActive ? "" : '<span class="sep"></span>' + window.t("ยังไม่มีจอใหญ่")}</span></div>
        </div>`;
    } else {
      el.innerHTML = `<div class="empty muted">${window.t(S.hostActive ? "ยังไม่มีเพลงในตอนนี้" : "ยังไม่มีจอใหญ่ เพลงจะรออยู่ในคิว")}</div>`;
    }
  }

  function render() {
    if (!S) return;

    // แจ้งว่ามีคลิปเล่นไม่ได้ถูกข้าม (ข้ามทันที ไม่ลอง ไม่รอ)
    if (S.lastSkip && S.lastSkip.at > lastSkipSeen) {
      lastSkipSeen = S.lastSkip.at;
      toast("ไม่สามารถเล่นวีดีโอได้", "err");
    }

    $("#guests").textContent = S.guests ? `${S.guests} ${window.t("ออนไลน์")}` : "";

    const isStaff = !!adminToken;

    // ปุ่มหยุด/เล่นในแถบผู้ดูแลใช้สถานะคำสั่งเดียวกับปุ่มบนจอใหญ่
    const ap = $("#adminPlayLabel");
    if (ap) {
      const playing = S.playback.requestedPlaying ?? S.playback.playing;
      ap.textContent = window.t(playing ? "หยุด" : "เล่น");
      const apIcon = $("#adminPlay use");
      if (apIcon) apIcon.setAttribute("href", playing ? "#i-pause" : "#i-play");
      const apBtn = $("#adminPlay");
      if (apBtn) apBtn.disabled = !S.now;
    }

    // ปุ่มผู้ดูทำตามสถานะจริง: หยุดรับเพลง
    const accL = $("#adminAcceptLabel");
    if (accL) accL.textContent = window.t(S.accepting === false ? "เปิดรับเพลง" : "หยุดรับเพลง");

    // ช่วงหยุดรับเพลง: ปิดช่องเพิ่มของคนฟัง พร้อมข้อความบอกเหตุผล
    const locked = S.accepting === false && !isStaff;
    if (locked) {
      const res = $("#results");
      if (res) res.innerHTML = "";
    }
    const lockNote = $("#lockNote");
    if (lockNote) lockNote.classList.toggle("hidden", !locked);
    const hintEl = $("#hint");
    if (hintEl) hintEl.classList.toggle("hidden", locked);
    const shootBtn = $("#shootBtn");
    if (shootBtn) shootBtn.disabled = locked;
    const linkIn = $("#link-input");
    if (linkIn) linkIn.disabled = locked;
    const searchIn = $("#q");
    if (searchIn) searchIn.disabled = locked;
    renderNowBlock();

    $("#qcount").innerHTML = S.queue.length
      ? `${S.queue.length} ${window.t("เพลง")}<span class="sep"></span>${window.t("ของคุณ")} ${S.mine}`
      : "";
    $("#queue").innerHTML = S.queue.length
      ? S.queue.map((it, i) =>
          songRow(
            it,
            isStaff
              ? `<div class="tools">
                  <button data-move="up" data-id="${esc(it.id)}" ${i === 0 ? "disabled" : ""}><svg class="ic"><use href="#i-up"></use></svg>ขึ้น</button>
                  <button data-move="down" data-id="${esc(it.id)}" ${i === S.queue.length - 1 ? "disabled" : ""}><svg class="ic"><use href="#i-down"></use></svg>ลง</button>
                  <button class="rm" data-remove="${esc(it.id)}"><svg class="ic"><use href="#i-trash"></use></svg>ลบ</button></div>`
              : it.mine
                ? `<div class="tools"><button class="btn small danger" data-remove="${esc(it.id)}"><svg class="ic"><use href="#i-trash"></use></svg>ลบ</button></div>`
                : "",
            i + 1
          )).join("")
      : '<div class="empty muted">คิวว่าง</div>';
    if (window.translatePage) window.translatePage();
    updateRoomBtn();
    tick();
  }

  function tick() {
    if (!S || !S.now) return;
    const pb = S.playback;
    // นับเวลาเฉพาะตอนที่จอใหญ่กำลังเล่นจริงเท่านั้น
    const running = pb.playing && S.hostActive !== false;
    const pos = pb.pos + (running ? Math.max(0, Date.now() / 1000 - pb.at) : 0);
    const dur = pb.dur || S.now.duration || 0;
    const capped = dur ? Math.min(pos, dur) : pos;
    const prog = $("#prog"), p = $("#pos");
    if (prog) prog.style.width = dur ? Math.min(100, (capped / dur) * 100) + "%" : "0";
    if (p) p.textContent = dur ? `${fmt(capped)} / ${fmt(dur)}` : fmt(capped);
  }
  setInterval(tick, 1000);

  document.body.addEventListener("click", async (e) => {
    const rm = e.target.closest("[data-remove]"), sk = e.target.closest("[data-skip]");
    const mv = e.target.closest("[data-move]"), c = e.target.closest("[data-cmd]"), ad = e.target.closest("[data-admin]");
    try {
      if (mv) await api("/wm/host/move", { room: ROOM, token: adminToken, id: mv.dataset.id, to: mv.dataset.move });
      if (c) await cmd({ action: c.dataset.cmd });
      if (ad && ad.dataset.admin === "skip" && S && S.now) {
        await api("/wm/skip", { room: ROOM, token: adminToken, id: S.now.id });
        toast("ข้ามแล้ว", "ok");
      }
      if (ad && ad.dataset.admin === "clear" && confirm(window.t("ล้างคิวทั้งหมดของห้องนี้?"))) {
        await api("/wm/host/clear", { room: ROOM, token: adminToken });
        toast("ล้างคิวแล้ว", "ok");
      }
      if (ad && ad.dataset.admin === "close") {
        if (!confirm(`${window.t("ปิดห้อง")} ${ROOM}?`)) return;
        await api("/wm/admin/close", { room: ROOM, token: adminToken });
        showClosed("admin");
      }
      if (rm) {
        const row = rm.closest(".song");
        if (row) row.style.opacity = "0.35";
        toast("ลบออกจากคิวแล้ว", "ok");
        await api("/wm/remove", { room: ROOM, token: adminToken, id: rm.dataset.remove }).catch(() => {
          if (row) row.style.opacity = "";
        });
      }
      if (sk) {
        await api("/wm/skip", { room: ROOM, token: adminToken, id: sk.dataset.skip });
        toast("ข้ามแล้ว", "ok");
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // ---------------------------------------------------------------- //
  // คู่มือ — แสดงอัตโนมัติทุกครั้งที่เปิดหน้า
  // ---------------------------------------------------------------- //
  const guide = $("#guide");
  guide.open = true;

  // ---------------------------------------------------------------- //
  // จอใหญ่ + ผู้ดูแล
  // ---------------------------------------------------------------- //
  // ปุ่มชื่อห้อง: เป็นปุ่ม (มี v/^ + กดเปิด) เฉพาะตอนชื่อยาวจนต้องตัด "..."
  const roomSw = $("#roomSw");
  const roomActions = $("#roomActions");
  const optionsBtn = $("#roomOptionsBtn");
  const roomOptions = $("#roomOptions");
  const nicknameForm = $("#nicknameForm");

  function showOptionPanel(panel) {
    $("#roomLanguages").classList.toggle("hidden", panel !== "language");
    nicknameForm.classList.toggle("hidden", panel !== "nickname");
    $("#changeLanguage").setAttribute("aria-expanded", String(panel === "language"));
    $("#changeNickname").setAttribute("aria-expanded", String(panel === "nickname"));
  }

  function showRoomOptions(open) {
    roomOptions.classList.toggle("hidden", !open);
    optionsBtn.setAttribute("aria-expanded", String(open));
    if (!open) showOptionPanel("");
  }

  function updateRoomBtn() {
    const lbl = $("#roomNameLbl");
    const btn = $("#roomBtn");
    if (!lbl || !btn) return;
    const truncated = lbl.scrollWidth > lbl.clientWidth + 1;
    btn.classList.toggle("plain", !truncated);
    if (!truncated) {
      $("#roomMenu").classList.add("hidden");
      roomSw.classList.remove("open");
    }
  }
  $("#roomBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    showRoomOptions(false);
    const btn = $("#roomBtn");
    if (btn.classList.contains("plain")) return;   // ชื่อโชว์ครบ = ไม่ใช่ปุ่ม กดไม่ทำอะไร
    const menu = $("#roomMenu");
    const open = menu.classList.toggle("hidden") === false;
    roomSw.classList.toggle("open", open);
  });
  window.addEventListener("resize", updateRoomBtn);
  document.addEventListener("click", (e) => {
    if (roomSw && !roomSw.contains(e.target)) {
      $("#roomMenu").classList.add("hidden");
      roomSw.classList.remove("open");
    }
    if (!roomActions.contains(e.target)) showRoomOptions(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !roomOptions.classList.contains("hidden")) {
      showRoomOptions(false);
      optionsBtn.focus();
    }
  });
  optionsBtn.setAttribute("aria-label", window.t("ตัวเลือกห้อง"));
  optionsBtn.onclick = () => showRoomOptions(roomOptions.classList.contains("hidden"));
  $("#changeLanguage").onclick = () => {
    showOptionPanel($("#roomLanguages").classList.contains("hidden") ? "language" : "");
  };
  $("#roomLanguages").querySelectorAll("[data-room-lang]").forEach((button) => {
    const selected = button.dataset.roomLang === window.WMLang;
    button.setAttribute("aria-pressed", String(selected));
    if (selected) button.classList.add("on");
    button.onclick = () => window.setWMLang(button.dataset.roomLang);
  });
  $("#changeNickname").onclick = () => {
    const open = nicknameForm.classList.contains("hidden");
    showOptionPanel(open ? "nickname" : "");
    if (open) {
      $("#nicknameError").textContent = "";
      $("#newNickname").value = nickname;
      $("#newNickname").focus();
    }
  };
  nicknameForm.onsubmit = async (e) => {
    e.preventDefault();
    const submit = $("#saveNickname");
    if (submit.disabled) return;
    submit.disabled = true;
    $("#nicknameError").textContent = "";
    try {
      const changed = await api("/wm/guest/nickname", { room: ROOM, nickname: $("#newNickname").value.trim() });
      nickname = changed.nickname;
      showRoomOptions(false);
      optionsBtn.focus();
      toast("บันทึกชื่อเล่นแล้ว", "ok");
    } catch (err) {
      $("#nicknameError").textContent = window.t(err.message);
    } finally {
      submit.disabled = false;
    }
  };

  $("#btnLeaveRoom").onclick = async () => {
    if (leaving) return;
    leaving = true;
    $("#btnLeaveRoom").disabled = true;
    try {
      await api("/wm/guest/leave", { room: ROOM });
      stopRoomStream();
      location.href = "/";
    } catch (err) {
      toast(err.message, "err");
      if (!closed && nickname && !es) connect();
    } finally {
      leaving = false;
      $("#btnLeaveRoom").disabled = false;
    }
  };

  $("#hostBtn").onclick = () => window.open("/host/" + encodeURIComponent(ROOM), "_blank");

  const closeSongLimitDialog = window.bindSongLimitDialog(
    $("#adminSongLimit"),
    () => adminToken ? S : null,
    (limit) => api("/wm/host/song-limit", { room: ROOM, token: adminToken, limit })
  );

  function setAdmin(token) {
    const wasAdmin = !!adminToken;
    adminToken = token || "";
    store.set("wm.admin." + ROOM, adminToken);
    if (wasAdmin && !adminToken) {
      closeSongLimitDialog();
      // ออกจากโหมดผู้ดูแล: ล้างผลค้นหา/ช่องพิมพ์ แล้วให้กติกาคนฟัง (รวมล็อกคิว) ทำงานตามปกติ
      const res = $("#results");
      if (res) res.innerHTML = "";
      const qEl = $("#q");
      if (qEl) qEl.value = "";
    }
    $("#adminBar").classList.toggle("hidden", !adminToken);
    $("#adminBtn").classList.toggle("on", !!adminToken);
    render();
  }
  function scrollToAdminBar() {
    $("#adminBar").scrollIntoView({ behavior: "smooth", block: "center" });
  }
  $("#adminBtn").onclick = () => {
    if (adminToken) return scrollToAdminBar();
    const form = $("#adminForm");
    form.classList.toggle("hidden");
    if (!form.classList.contains("hidden")) $("#adminPw").focus();
  };
  $("#adminForm").onsubmit = async (e) => {
    e.preventDefault();
    const pw = $("#adminPw").value;
    if (!pw) return;
    try {
      const { token } = await api("/wm/admin/login", { room: ROOM, password: pw });
      setAdmin(token);
      $("#adminForm").classList.add("hidden");
      $("#adminPw").value = "";
      scrollToAdminBar();
      toast("เป็นผู้ดูแลห้องนี้แล้ว", "ok");
    } catch (err) {
      toast(err.message, "err");
      $("#adminPw").select();
    }
  };
  $("#adminOut").onclick = () => {
    setAdmin("");
    toast("ออกจากโหมดผู้ดูแลแล้ว", "ok");
  };

  $("#adminAccept").addEventListener("click", async () => {
    if (!S || !adminToken) return;
    const on = S.accepting === false;
    if (!on && !confirm(window.t("หยุดรับเพลงชั่วคราว? (คิวเดิมยังอยู่)"))) return;
    try {
      await api("/wm/host/accepting", { room: ROOM, token: adminToken, on });
      toast(on ? "เปิดรับเพลงแล้ว" : "หยุดรับเพลงแล้ว", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // หน้าเข้าห้องและหน้าสำรอง (ชื่อห้องผิด / ห้องถูกปิด)
  // ---------------------------------------------------------------- //
  function hideGuest() {
    closeSongLimitDialog();
    stopRoomStream();
    S = null;
    nickname = "";
    lastNowKey = null;
    for (const old of activeToasts) dismissToast(old);
    showRoomOptions(false);
    $("#guest").classList.add("hidden");
    $("#adminBtn").classList.add("hidden");
    $("#adminForm").classList.add("hidden");
    $("#hostBtn").classList.add("hidden");
    $("#landing").classList.remove("hidden");
  }

  function showClosed(reason, entering = false) {
    if (closed) return;
    closed = true;
    hideGuest();
    clearInvite();
    setAdmin("");
    $("#accessForm").classList.add("hidden");
    $("#joinForm").classList.remove("hidden");
    const roomName = entering ? `"${ROOM}"` : ROOM;
    let msg = entering ? "ถูกปิดแล้ว สร้างห้องใหม่ด้วยชื่อห้องเดิมได้เลย" : "ถูกปิดแล้ว";
    if (reason === "admin") msg = "ถูกผู้ดูแลปิดแล้ว";
    else if (reason === "timeout") msg = "ปิดแล้ว (จอใหญ่ไม่อยู่นานเกิน 5 นาที)";
    const landingMsg = $("#landingMsg");
    landingMsg.classList.remove("room-title");
    landingMsg.textContent = reason === "missing"
      ? `${window.t("ไม่มีห้อง")} "${ROOM}" ${window.t("ลองเช็กชื่อห้องอีกที")}`
      : `${window.t("ห้อง")} ${roomName} ${window.t(msg)}`;
    $("#joinKey").value = entering ? ROOM : "";
    document.title = "WaterMusic";
  }

  function updatePinField() {
    $("#pinField").classList.toggle("hidden", !!invite);
    $("#joinPin").disabled = !!invite;
  }

  function showAccess(msg = "") {
    if (closed) return;
    hideGuest();
    const landingMsg = $("#landingMsg");
    landingMsg.classList.add("room-title");
    landingMsg.textContent = `${window.t("ห้อง")} ${ROOM}`;
    $("#joinForm").classList.add("hidden");
    $("#accessForm").classList.remove("hidden");
    $("#accessError").textContent = window.t(msg);
    updatePinField();
    $("#joinNickname").focus();
  }

  $("#accessForm").onsubmit = async (e) => {
    e.preventDefault();
    const submit = $("#accessBtn");
    if (submit.disabled) return;
    submit.disabled = true;
    $("#accessError").textContent = "";
    try {
      const credential = invite ? { invite } : { pin: $("#joinPin").value.trim() };
      await api("/wm/guest/join", { room: ROOM, nickname: $("#joinNickname").value.trim(), ...credential });
      await enterRoom(true);
    } catch (err) {
      if (err.code === "invalid_invite") {
        clearInvite();
        updatePinField();
        $("#joinPin").focus();
      }
      $("#accessError").textContent = window.t(err.message);
    } finally {
      submit.disabled = false;
    }
  };

  $("#joinForm").onsubmit = (e) => {
    e.preventDefault();
    const k = ($("#joinKey").value || "").trim().slice(0, 40);
    if (k) location.href = "/r/" + encodeURIComponent(k);
  };

  // ---------------------------------------------------------------- //
  // อัปเดตสด (SSE)
  // ---------------------------------------------------------------- //
  let es = null;
  let reconnectTimer = null;

  function stopRoomStream() {
    clearTimeout(reconnectTimer);
    if (es) {
      es.close();
      es = null;
    }
  }

  async function showRoomEnd(r, entering = false) {
    if (r.status !== 404 && r.status !== 410) return false;
    const reason = r.status === 404 ? "missing" : (await r.json().catch(() => ({}))).reason;
    showClosed(reason, entering);
    return true;
  }

  function connect() {
    const source = new EventSource(
      "/wm/events?role=guest&room=" + encodeURIComponent(ROOM)
    );
    es = source;
    source.addEventListener("state", (e) => {
      if (closed || es !== source) return;
      S = JSON.parse(e.data);
      if (S.closed) return showClosed(S.closed);
      if (S.nickname) nickname = S.nickname;
      render();
    });
    source.addEventListener("closed", (e) => {
      if (closed || es !== source) return;
      showClosed(JSON.parse(e.data).reason);
    });
    source.onerror = async () => {
      if (es !== source) return;
      source.close();
      es = null;
      if (closed || leaving) return;
      try {
        const r = await fetch("/wm/room?room=" + encodeURIComponent(ROOM));
        if (await showRoomEnd(r)) return;
        if (r.status === 401 || (r.ok && !(await r.json()).nickname)) {
          return showAccess("กรุณาเข้าห้องก่อน");
        }
      } catch (_) {}
      if (closed) return;
      clearTimeout(reconnectTimer);
      reconnectTimer = setTimeout(connect, 2500);
    };
  }

  async function enterRoom(afterJoin = false) {
    if (!ROOM) return location.replace("/");
    $("#roomNameLbl").textContent = ROOM;
    $("#roomFullName").textContent = ROOM;
    let state;
    try {
      const r = await fetch("/wm/room?room=" + encodeURIComponent(ROOM));
      if (await showRoomEnd(r, true)) return;
      if (r.ok) state = await r.json();
      else if (r.status !== 401) return showAccess("เกิดข้อผิดพลาด");
    } catch (_) {
      return showAccess("เกิดข้อผิดพลาด");
    }
    if (!state?.nickname) return showAccess(afterJoin ? "เบราว์เซอร์ไม่สามารถจดจำการเข้าห้องได้" : "");
    if (closed) return;
    nickname = state.nickname;
    S = state;
    clearInvite();
    store.set("wm.lastRoom", ROOM);
    document.title = "WaterMusic";
    $("#landing").classList.add("hidden");
    $("#guest").classList.remove("hidden");
    $("#hostBtn").classList.remove("hidden");
    $("#adminBtn").classList.remove("hidden");
    setAdmin(adminToken);
    if (adminToken) {
      try {
        const chk = await fetch(
          "/wm/admin/check?room=" + encodeURIComponent(ROOM) + "&token=" + encodeURIComponent(adminToken)
        );
        if (await showRoomEnd(chk, true)) return;
        if (!chk.ok) {
          setAdmin("");
          toast("สิทธิ์ผู้ดูแลหมดอายุ", "err");
        }
      } catch (_) {}
    }
    if (!closed && nickname) connect();
  }

  enterRoom();
})();
