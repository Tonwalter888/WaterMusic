/* WaterMusic — หน้าผู้ฟัง: เพิ่มเพลงเข้าคิว */
(function () {
  const $ = (s) => document.querySelector(s);
  const store = {
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  };

  const segs = location.pathname.split("/").filter(Boolean);
  const roomIdx = segs.indexOf("r");
  const ROOM = decodeURIComponent(roomIdx >= 0 && segs[roomIdx + 1] ? segs[roomIdx + 1] : "");
  let invite = new URLSearchParams(location.hash.slice(1)).get("invite") || "";
  let nickname = "";
  let S = null;
  let adminSession = null;
  let closed = false, leaving = false, adminRequest = false;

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
    const session = adminSession;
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
      } else if (body?.role === "admin" && session && adminSession === session &&
                 (r.status === 401 || j.code === "staff_required")) {
        // สิทธิ์หมดอายุ (host เปลี่ยนรหัส/เปิดห้องใหม่) — เครื่องนี้เคยคุม จึงแจ้งเฉพาะที่นี่
        setAdmin(false);
        toast("สิทธิ์ผู้ดูแลหมดอายุ", "err");
      }
      const error = new Error(msg);
      error.code = j.code;
      throw error;
    }
    return j;
  }
  const cmd = (body) => api("/wm/host/cmd", { ...body, room: ROOM, role: "admin" });
  const queueRole = () => adminSession ? "admin" : "guest";

  // ---------------------------------------------------------------- //
  // เพิ่มเพลง
  // ---------------------------------------------------------------- //
  const looksLikeLink = (s) => /youtu\.?be|youtube\.com|^[\w-]{11}$/.test(s);

  async function add(payload, resultRow) {
    try {
      if (S && S.accepting === false && !adminSession) {
        toast("ห้องปิดรับเพลงชั่วคราว", "err");
        return;
      }
      await api("/wm/add", { ...payload, room: ROOM, role: queueRole() });
      toast("เพิ่มเพลงแล้ว", "ok");
      $("#q").value = "";
      $("#results").innerHTML = "";
    } catch (e) {
      const ageRestricted = e.code === "age_restricted";
      if (ageRestricted) resultRow?.remove();
      toast(ageRestricted ? "วิดีโอนี้จำกัดอายุ" : e.message, "err");
    }
  }

  $("#shootForm").onsubmit = async (e) => {
    e.preventDefault();
    const q = $("#q").value.trim();
    if (!q) return;
    if (looksLikeLink(q)) return add({ url: q });
    $("#shootBtn").disabled = true;
    $("#results").innerHTML = `<div class="muted search-note">${window.t("กำลังค้นใน YouTube…")}</div>`;
    if (window.translatePage) window.translatePage();
    try {
      const { results } = await api("/wm/search?" + new URLSearchParams({ q, room: ROOM }));
      $("#results").innerHTML = results.length
        ? results.map((r) => `
          <div class="song" data-id="${esc(r.videoId)}">
            <img class="${r.art ? "art" : ""}" src="${esc(r.art || r.thumb)}" alt="" loading="lazy">
            <div class="meta"><div class="title">${esc(r.title)}</div>
              <div class="sub">${[r.author, r.duration ? fmt(r.duration) : ""].filter(Boolean).map(esc).join('<span class="sep"></span>')}</div></div>
            <div class="add"><svg class="ic"><use href="#i-plus"></use></svg>เพิ่ม</div>
          </div>`).join("")
        : '<div class="muted search-note">ไม่เจอเพลง ลองชื่ออื่นดูนะ</div>';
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
    if (row) add({ videoId: row.dataset.id }, row);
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
    const isStaff = !!adminSession;
    const hasSong = !!S.now;
    const key = hasSong
      ? JSON.stringify([S.now.id, S.now.mine, isStaff, S.now.nickname, S.now.title, S.now.author, S.now.thumb, S.now.duration])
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

    const isStaff = !!adminSession;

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
      if (mv) await api("/wm/host/move", { room: ROOM, role: "admin", id: mv.dataset.id, to: mv.dataset.move });
      if (c) await cmd({ action: c.dataset.cmd });
      if (ad && ad.dataset.admin === "skip" && S && S.now) {
        await api("/wm/skip", { room: ROOM, role: "admin", id: S.now.id });
        toast("ข้ามแล้ว", "ok");
      }
      if (ad && ad.dataset.admin === "clear") {
        const session = adminSession;
        if (!session || !(await window.confirmRoomAction("ล้างคิวทั้งหมดของห้องนี้?")) || adminSession !== session) return;
        await api("/wm/host/clear", { room: ROOM, role: "admin" });
        toast("ล้างคิวแล้ว", "ok");
      }
      if (ad && ad.dataset.admin === "close") {
        const session = adminSession;
        if (!session || !(await window.confirmRoomAction(`${window.t("ปิดห้อง")} ${ROOM}?`)) || adminSession !== session) return;
        await api("/wm/admin/close", { room: ROOM, role: "admin" });
        showClosed("admin");
      }
      if (rm) {
        const row = rm.closest(".song");
        if (row) row.style.opacity = "0.35";
        toast("ลบออกจากคิวแล้ว", "ok");
        await api("/wm/remove", { room: ROOM, role: queueRole(), id: rm.dataset.remove }).catch(() => {
          if (row) row.style.opacity = "";
        });
      }
      if (sk) {
        await api("/wm/skip", { room: ROOM, role: queueRole(), id: sk.dataset.skip });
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
  const roomBtn = $("#roomBtn");
  const roomMenu = $("#roomMenu");
  const roomActions = $("#roomActions");
  const optionsBtn = $("#roomOptionsBtn");
  const roomOptions = $("#roomOptions");
  const changeLanguage = $("#changeLanguage");
  const roomLanguages = $("#roomLanguages");
  const changeNickname = $("#changeNickname");
  const nicknameForm = $("#nicknameForm");
  const nicknameInput = $("#newNickname");
  const adminBtn = $("#adminBtn");
  const adminForm = $("#adminForm");
  const adminPw = $("#adminPw");

  function showRoomName(open) {
    roomMenu.toggleAttribute("inert", !open);
    roomSw.classList.toggle("open", open);
    roomBtn.setAttribute("aria-expanded", String(open));
  }

  function showOptionPanel(panel) {
    const languageOpen = panel === "language";
    const nicknameOpen = panel === "nickname";
    roomLanguages.toggleAttribute("inert", !languageOpen);
    changeLanguage.setAttribute("aria-expanded", String(languageOpen));
    nicknameForm.toggleAttribute("inert", !nicknameOpen);
    changeNickname.setAttribute("aria-expanded", String(nicknameOpen));
  }

  function showRoomOptions(open) {
    if (!open) showOptionPanel("");
    roomOptions.toggleAttribute("inert", !open);
    optionsBtn.setAttribute("aria-expanded", String(open));
  }

  function updateRoomBtn() {
    const lbl = $("#roomNameLbl");
    if (!lbl || !roomBtn) return;
    const truncated = lbl.scrollWidth > lbl.clientWidth + 1;
    roomBtn.classList.toggle("plain", !truncated);
    if (!truncated) showRoomName(false);
  }
  roomBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    showRoomOptions(false);
    if (roomBtn.classList.contains("plain")) return;   // ชื่อโชว์ครบ = ไม่ใช่ปุ่ม กดไม่ทำอะไร
    showRoomName(roomMenu.hasAttribute("inert"));
  });
  window.addEventListener("resize", updateRoomBtn);
  document.addEventListener("click", (e) => {
    if (!roomSw.contains(e.target)) showRoomName(false);
    if (!roomActions.contains(e.target)) showRoomOptions(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!roomOptions.hasAttribute("inert")) {
      showRoomOptions(false);
      optionsBtn.focus();
    } else if (!roomMenu.hasAttribute("inert")) {
      showRoomName(false);
      roomBtn.focus();
    } else if (!adminForm.hasAttribute("inert")) {
      showAdminForm(false);
      adminBtn.focus();
    }
  });
  optionsBtn.setAttribute("aria-label", window.t("ตัวเลือกห้อง"));
  optionsBtn.onclick = () => showRoomOptions(roomOptions.hasAttribute("inert"));
  changeLanguage.onclick = () => {
    showOptionPanel(roomLanguages.hasAttribute("inert") ? "language" : "");
  };
  roomLanguages.querySelectorAll("[data-room-lang]").forEach((button) => {
    const selected = button.dataset.roomLang === window.WMLang;
    button.setAttribute("aria-pressed", String(selected));
    if (selected) button.classList.add("on");
    button.onclick = () => window.setWMLang(button.dataset.roomLang);
  });
  changeNickname.onclick = () => {
    const open = nicknameForm.hasAttribute("inert");
    showOptionPanel(open ? "nickname" : "");
    if (open) {
      $("#nicknameError").textContent = "";
      nicknameInput.value = nickname;
      nicknameInput.focus();
    }
  };
  nicknameForm.onsubmit = async (e) => {
    e.preventDefault();
    const submit = $("#saveNickname");
    if (submit.disabled) return;
    submit.disabled = true;
    $("#nicknameError").textContent = "";
    try {
      const changed = await api("/wm/guest/nickname", { room: ROOM, nickname: nicknameInput.value.trim() });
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
    if (leaving || adminRequest) return;
    leaving = true;
    $("#btnLeaveRoom").disabled = true;
    try {
      await api("/wm/guest/leave", { room: ROOM });
      stopRoomStream();
      location.href = "/";
      return;
    } catch (err) {
      toast(err.message, "err");
    } finally {
      leaving = false;
      $("#btnLeaveRoom").disabled = false;
    }
    if (!es) connect();
  };

  $("#hostBtn").onclick = () => window.open("/host/" + encodeURIComponent(ROOM), "_blank", "noopener");

  const closeSongLimitDialog = window.bindSongLimitDialog(
    $("#adminSongLimit"),
    () => adminSession ? S : null,
    (limit) => api("/wm/host/song-limit", { room: ROOM, role: "admin", limit }),
    toast
  );

  function setAdmin(active) {
    const wasAdmin = !!adminSession;
    // Local identity for stale dialog/request checks; authentication lives in the cookie.
    adminSession = active ? adminSession || {} : null;
    if (wasAdmin && !adminSession) {
      closeSongLimitDialog();
      window.cancelRoomConfirmation();
      // ออกจากโหมดผู้ดูแล: ล้างผลค้นหา/ช่องพิมพ์ แล้วให้กติกาคนฟัง (รวมล็อกคิว) ทำงานตามปกติ
      const res = $("#results");
      if (res) res.innerHTML = "";
      const qEl = $("#q");
      if (qEl) qEl.value = "";
    }
    $("#adminBar").classList.toggle("hidden", !adminSession);
    render();
  }
  function showAdminForm(open) {
    adminForm.toggleAttribute("inert", !open);
    adminBtn.setAttribute("aria-expanded", String(open));
  }
  function scrollToAdminBar() {
    $("#adminBar").scrollIntoView({ behavior: "smooth", block: "center" });
  }
  adminBtn.onclick = () => {
    if (adminSession) return scrollToAdminBar();
    const open = adminForm.hasAttribute("inert");
    showAdminForm(open);
    if (open) adminPw.focus();
  };
  adminForm.onsubmit = async (e) => {
    e.preventDefault();
    const pw = adminPw.value;
    if (!pw || adminRequest || leaving || !S) return;
    adminRequest = true;
    try {
      await api("/wm/admin/login", { room: ROOM, password: pw });
      if (closed || !S) return;
      setAdmin(true);
      connect();
      showAdminForm(false);
      adminPw.value = "";
      scrollToAdminBar();
      toast("เป็นผู้ดูแลห้องนี้แล้ว", "ok");
    } catch (err) {
      toast(err.message, "err");
      adminPw.select();
    } finally {
      adminRequest = false;
    }
  };
  $("#adminOut").onclick = async () => {
    if (adminRequest || leaving) return;
    adminRequest = true;
    try {
      await api("/wm/admin/logout", { room: ROOM });
      setAdmin(false);
      connect();
      toast("ออกจากโหมดผู้ดูแลแล้ว", "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      adminRequest = false;
    }
  };

  $("#adminAccept").addEventListener("click", async () => {
    if (!S || !adminSession) return;
    const session = adminSession;
    const on = S.accepting === false;
    if (!on && !(await window.confirmRoomAction("หยุดรับเพลงชั่วคราว? (คิวเดิมยังอยู่)"))) return;
    if (adminSession !== session) return;
    try {
      await api("/wm/host/accepting", { room: ROOM, role: "admin", on });
      toast(on ? "เปิดรับเพลงแล้ว" : "หยุดรับเพลงแล้ว", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // หน้าเข้าห้องและหน้าสำรอง (ชื่อห้องผิด / ห้องถูกปิด)
  // ---------------------------------------------------------------- //
  function hideGuest() {
    closeSongLimitDialog();
    window.cancelRoomConfirmation();
    stopRoomStream();
    S = null;
    setAdmin(false);
    nickname = "";
    lastNowKey = null;
    for (const old of activeToasts) dismissToast(old);
    showRoomName(false);
    showRoomOptions(false);
    $("#guest").classList.add("hidden");
    adminBtn.classList.add("hidden");
    showAdminForm(false);
    adminPw.value = "";
    $("#hostBtn").classList.add("hidden");
    $("#landing").classList.remove("hidden");
  }

  function showClosed(reason, entering = false) {
    if (closed) return;
    closed = true;
    hideGuest();
    clearInvite();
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
    reconnectTimer = null;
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
    if (closed || leaving || !nickname) return;
    stopRoomStream();
    const source = new EventSource(
      "/wm/events?role=guest&room=" + encodeURIComponent(ROOM)
    );
    es = source;
    source.addEventListener("state", (e) => {
      if (closed || es !== source) return;
      S = JSON.parse(e.data);
      if (S.closed) return showClosed(S.closed);
      if (S.nickname) nickname = S.nickname;
      if (!!adminSession !== S.admin) setAdmin(S.admin);
      else render();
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
        if (es || closed || leaving) return;
        if (await showRoomEnd(r)) return;
        if (r.status === 401) return showAccess("กรุณาเข้าห้องก่อน");
        if (r.ok) {
          const state = await r.json();
          if (es || closed || leaving) return;
          if (!state.nickname) return showAccess("กรุณาเข้าห้องก่อน");
          setAdmin(state.admin);
        }
      } catch (_) {}
      if (es || closed || leaving) return;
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
    $("#joinPin").value = "";
    store.set("wm.lastRoom", ROOM);
    document.title = "WaterMusic";
    $("#landing").classList.add("hidden");
    $("#guest").classList.remove("hidden");
    $("#hostBtn").classList.remove("hidden");
    $("#adminBtn").classList.remove("hidden");
    setAdmin(state.admin);
    if (!closed && nickname) connect();
  }

  enterRoom();
})();
