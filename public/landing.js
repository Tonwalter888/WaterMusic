/* WaterMusic — หน้าแรก: เลือกห้อง */
(function () {
  const $ = (s) => document.querySelector(s);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  };

  // ชื่อห้อง case-sensitive: เก็บตามที่พิมพ์ ไม่แต่งตัวอักษร (ตัดเฉพาะยาวเกิน 40)
  const cleanName = (v) => (v || "").trim().slice(0, 40);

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

  $("#joinKey").value = store.get("wm.lastRoom") || "";
  $("#joinForm").onsubmit = (e) => {
    e.preventDefault();
    const key = cleanName($("#joinKey").value);
    if (!key) return $("#joinKey").focus();
    store.set("wm.lastRoom", key);
    location.href = "/r/" + encodeURIComponent(key);
  };

  // ปุ่มมุมจอ "จอใหญ่" -> ไปที่ /host/<key>
  const hostBtn = $("#hostBtn");
  const hostForm = $("#hostForm");
  function showHostForm(open) {
    hostForm.toggleAttribute("inert", !open);
    hostBtn.setAttribute("aria-expanded", String(open));
  }
  hostBtn.onclick = () => {
    const open = hostForm.hasAttribute("inert");
    showHostForm(open);
    if (open) {
      $("#hostKey").value = $("#joinKey").value || store.get("wm.lastRoom") || "";
      $("#hostKey").focus();
    }
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !hostForm.hasAttribute("inert")) {
      showHostForm(false);
      hostBtn.focus();
    }
  });
  hostForm.onsubmit = (e) => {
    e.preventDefault();
    const key = cleanName($("#hostKey").value);
    if (!key) return $("#hostKey").focus();
    store.set("wm.lastRoom", key);
    location.href = "/host/" + encodeURIComponent(key);
  };

  if (!store.get("wm.lastRoom")) toast('หน้าใหม่ใช่ไหม? กดปุ่ม "จอใหญ่" (มุมขวาล่าง) เพื่อเริ่มห้อง', "");
})();
