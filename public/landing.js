/* WaterMusic — หน้าแรก: การ์ดเลือกผู้ฟัง/จอใหญ่ และฟอร์มเข้าห้องชุดเดียวกัน */
(function () {
  const $ = (s) => document.querySelector(s);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
    remove(k) { try { localStorage.removeItem(k); } catch (_) {} },
  };
  const nickKey = (room) => "wm.nick." + room;
  const cleanName = (v) => (v || "").trim().slice(0, 40);
  const validRoomName = (v) => /^[A-Za-z0-9]{1,40}$/.test(cleanName(v));
  function sanitizeRoomNameInput(input) {
    const value = input.value;
    const filtered = value.replace(/[^A-Za-z0-9]/g, "").slice(0, 40);
    if (filtered === value) return;
    const caret = input.selectionStart ?? value.length;
    const position = value.slice(0, caret).replace(/[^A-Za-z0-9]/g, "").length;
    input.value = filtered;
    input.setSelectionRange(Math.min(position, filtered.length), Math.min(position, filtered.length));
  }
  function restrictRoomNameInput(input) {
    input.addEventListener("input", () => sanitizeRoomNameInput(input));
    sanitizeRoomNameInput(input);
  }

  function readSavedNick(room) {
    if (!room) return null;
    try {
      const parsed = JSON.parse(store.get(nickKey(room)) || "null");
      if (parsed && typeof parsed.roomId === "string" && typeof parsed.nickname === "string") return parsed;
    } catch (_) {}
    return null;
  }

  function saveNick(room, roomId, nickname) {
    if (!room || !roomId || !nickname) return;
    store.set(nickKey(room), JSON.stringify({ roomId, nickname }));
  }

  function clearSavedNick(room) {
    if (!room) return;
    store.remove(nickKey(room));
  }

  const deck = $("#entryDeck");
  const panels = {
    cards: deck.querySelector('[data-panel="cards"]'),
    listener: deck.querySelector('[data-panel="listener"]'),
    host: deck.querySelector('[data-panel="host"]'),
  };
  const listenerError = $("#listenerError");
  const hostError = $("#hostError");
  const hostTakeover = $("#hostTakeover");

  // ล้างข้อความ error ทันทีเมื่อเปลี่ยนหน้า/รีเฟรช
  function clearErrors() {
    listenerError.textContent = "";
    hostError.textContent = "";
    hostTakeover.classList.add("hidden");
  }

  function showView(view, focus = true) {
    deck.dataset.view = view;
    deck.scrollLeft = 0;
    Object.entries(panels).forEach(([name, el]) => {
      el.toggleAttribute("inert", name !== view);
    });
    clearErrors();
    if (!focus) return;
    const focusOpts = { preventScroll: true };
    setTimeout(() => {
      if (deck.dataset.view !== view) return;
      deck.scrollLeft = 0;
      if (view === "listener") {
        if (!$("#joinRoom").value) $("#joinRoom").focus(focusOpts);
        else if (!$("#joinPin").disabled && !$("#joinPin").value) $("#joinPin").focus(focusOpts);
        else $("#joinNickname").focus(focusOpts);
      } else if (view === "host") {
        if (!$("#hostRoom").value) $("#hostRoom").focus(focusOpts);
        else $("#hostPw").focus(focusOpts);
      } else {
        deck.querySelector('[data-open="listener"]')?.focus(focusOpts);
      }
    }, 330);
  }

  deck.querySelectorAll("[data-open]").forEach((btn) => {
    btn.onclick = () => showView(btn.dataset.open);
  });
  deck.querySelectorAll("[data-back]").forEach((btn) => {
    btn.onclick = () => showView("cards");
  });

  // เติมชื่อห้องล่าสุดไว้ให้สะดวก แต่ไม่โชว์ error ใด ๆ ตอนเปิดหน้า
  const lastRoom = cleanName(store.get("wm.lastRoom"));
  if (lastRoom) {
    $("#joinRoom").value = lastRoom;
    $("#hostRoom").value = lastRoom;
  }
  restrictRoomNameInput($("#joinRoom"));
  restrictRoomNameInput($("#hostRoom"));

  // เช็ก roomId ของฟอร์มผู้ฟังเมื่อกรอกชื่อห้องเสร็จ เพื่อเติมหรือล้างชื่อเล่นเก่าให้ตรงรอบ
  let nickCheckSeq = 0;
  async function syncNicknameForRoom(room) {
    const key = cleanName(room);
    const seq = ++nickCheckSeq;
    if (!key) {
      $("#joinNickname").value = "";
      return;
    }
    try {
      const r = await fetch("/wm/room/info?room=" + encodeURIComponent(key));
      if (seq !== nickCheckSeq) return;
      if (!r.ok) {
        clearSavedNick(key);
        $("#joinNickname").value = "";
        return;
      }
      const info = await r.json().catch(() => ({}));
      if (seq !== nickCheckSeq) return;
      const saved = readSavedNick(key);
      if (saved && info.roomId && saved.roomId === info.roomId) {
        $("#joinNickname").value = saved.nickname;
      } else {
        clearSavedNick(key);
        $("#joinNickname").value = "";
      }
    } catch (_) {}
  }

  $("#joinRoom").addEventListener("change", (e) => syncNicknameForRoom(e.target.value));
  $("#joinRoom").addEventListener("blur", (e) => syncNicknameForRoom(e.target.value));

  // ซัพพอร์ตปุ่มเข้าห้องผู้ฟังโดยตรง (ผิดแสดง error เหนือปุ่มสีฟ้า)
  $("#listenerForm").onsubmit = async (e) => {
    e.preventDefault();
    const btn = $("#listenerBtn");
    if (btn.disabled) return;
    listenerError.textContent = "";
    const room = cleanName($("#joinRoom").value);
    const pin = $("#joinPin").value.trim();
    const nickname = $("#joinNickname").value.trim();
    if (!room) {
      listenerError.textContent = window.t("ใส่ชื่อห้องก่อน");
      return $("#joinRoom").focus();
    }
    if (!validRoomName(room)) {
      listenerError.textContent = window.t("ชื่อห้องต้องใช้ตัวอักษรภาษาอังกฤษและตัวเลข 1-40 ตัวเท่านั้น");
      return $("#joinRoom").focus();
    }
    if (!/^[0-9]{6}$/.test(pin)) {
      listenerError.textContent = window.t("รหัสเข้าห้องไม่ถูกต้อง");
      return $("#joinPin").focus();
    }
    if (!nickname) {
      listenerError.textContent = window.t("ใส่ชื่อเล่น 1–24 ตัวอักษร");
      return $("#joinNickname").focus();
    }
    await window.withButtonLoading(btn, async () => {
    try {
      const r = await fetch("/wm/guest/join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room, pin, nickname }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        if (r.status === 404 || r.status === 410) {
          // ห้องไม่มี/ถูกปิดไปก่อนเข้า — โชว์แบบ "ไม่พบห้อง" เหมือนกัน
          clearSavedNick(room);
          listenerError.textContent = `${window.t("ไม่พบห้อง")} "${room}"`;
          return;
        }
        listenerError.textContent = window.t(j.error || "เกิดข้อผิดพลาด");
        return;
      }
      store.set("wm.lastRoom", room);
      if (j.roomId) saveNick(room, j.roomId, j.nickname || nickname);
      location.href = "/r/" + encodeURIComponent(room);
    } catch (_) {
      listenerError.textContent = window.t("เกิดข้อผิดพลาด");
    }
    }, { onTimeout: (err) => { listenerError.textContent = window.t(err.message); } });
  };

  // ฟอร์มจอใหญ่: ป้ายเดียวคงที่ "สร้างห้อง" ไม่ถามเซิร์ฟเวอร์แบบสดขณะพิมพ์
  let hostPending = false;
  async function submitHost(force) {
    if (hostPending) return;
    hostError.textContent = "";
    if (!force) hostTakeover.classList.add("hidden");
    const room = cleanName($("#hostRoom").value);
    const password = $("#hostPw").value;
    if (!room) {
      hostError.textContent = window.t("ใส่ชื่อห้องก่อน");
      return $("#hostRoom").focus();
    }
    if (!validRoomName(room)) {
      hostError.textContent = window.t("ชื่อห้องต้องใช้ตัวอักษรภาษาอังกฤษและตัวเลข 1-40 ตัวเท่านั้น");
      return $("#hostRoom").focus();
    }
    if (!password) {
      hostError.textContent = window.t("ใส่รหัสห้องก่อน (ถ้าเป็นห้องใหม่ ตั้งเองได้เลย)");
      return $("#hostPw").focus();
    }
    hostPending = true;
    const activeBtn = force ? $("#hostTakeBtn") : $("#hostCreateBtn");
    const otherBtn = force ? $("#hostCreateBtn") : $("#hostTakeBtn");
    otherBtn.disabled = true;
    try {
    await window.withButtonLoading(activeBtn, async () => {
    try {
      const r = await fetch("/wm/host/claim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room, password, force }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) {
        if (r.status === 409) {
          hostTakeover.classList.remove("hidden");
          return;
        }
        hostError.textContent = window.t(j.error || "ยึดห้องไม่สำเร็จ");
        return;
      }
      store.set("wm.lastRoom", j.room || room);
      if (j.created) {
        try { sessionStorage.setItem("wm.createdToast", j.room || room); } catch (_) {}
      }
      location.href = "/host/" + encodeURIComponent(j.room || room);
    } catch (_) {
      hostError.textContent = window.t("เกิดข้อผิดพลาด");
    }
    }, { onTimeout: (err) => { hostError.textContent = window.t(err.message); } });
    } finally {
      hostPending = false;
      otherBtn.disabled = false;
    }
  }

  function updateHostJoinUrl() {
    const el = $("#hostJoinUrl");
    if (!el) return;
    const room = cleanName($("#hostRoom").value);
    el.textContent = location.origin + "/r/" + (room ? encodeURIComponent(room) : "");
  }
  $("#hostCreateForm").onsubmit = (e) => {
    e.preventDefault();
    submitHost(false);
  };
  $("#hostTakeBtn").onclick = () => submitHost(true);
  $("#hostRoom").addEventListener("input", () => {
    hostTakeover.classList.add("hidden");
    updateHostJoinUrl();
  });
  $("#hostPw").addEventListener("input", () => hostTakeover.classList.add("hidden"));
  updateHostJoinUrl();
  clearErrors();
})();
