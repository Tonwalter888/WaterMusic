/* WaterMusic — ระบบสลับภาษา TH/EN (default: TH)
   แปลข้อความทั้งหน้าอัตโนมัติ + ปุ่มลูกโลก (มีตัว v/^ บอกสถานะเมนู) */
(function () {
  "use strict";

  const LS_KEY = "wm.lang";
  let LANG = "th";
  try { LANG = localStorage.getItem(LS_KEY) || "th"; } catch (_) {}
  if (LANG !== "en") LANG = "th";

  // ---- ดิกชันนารี: ไทย -> อังกฤษ (key = ข้อความไทยที่ใช้จริงในเว็บ) ----
  const MAP = {
    // ทั่วไป
    "ชื่อห้อง": "Room name",
    "รหัสห้อง": "Room password",
    "รหัสห้อง (ถ้าเป็นห้องใหม่ ตั้งเองได้เลย)": "Room password (for a new room, pick your own)",
    "เข้าห้อง": "Join room",
    "เข้า": "Enter",
    "สร้าง": "Create",
    "สร้างห้อง": "Create room",
    "จอใหญ่": "Big screen",
    "ออกห้อง": "Leave room",
    "ผู้ดูแล": "Admin",
    "ออกจากผู้ดูแล": "Exit admin",
    "ควบคุมจอใหญ่": "Control big screen",
    "กลับหน้าแรก": "Back to home",
    "เล่น": "Play",
    "หยุด": "Pause",
    "ข้าม": "Skip",
    "เริ่มใหม่": "Restart",
    "ลดเสียง": "Volume down",
    "เพิ่มเสียง": "Volume up",
    "เต็มจอ": "Fullscreen",
    "ออกจากเต็มจอ": "Exit fullscreen",
    "ซ่อนคิว": "Hide queue",
    "แสดงคิว": "Show queue",
    "ล้างคิว": "Clear queue",
    "ปิดห้อง": "Close room",
    "หยุดรับเพลง": "Stop accepting songs",
    "เปิดรับเพลง": "Resume accepting songs",
    "ขึ้น": "Up",
    "ลง": "Down",
    "ลบ": "Delete",
    "เพิ่ม": "Add",
    "แสดง": "show",
    "ซ่อน": "hide",

    // หน้าแรก
    "ใส่ชื่อห้องที่ขึ้นบนจอใหญ่ หรือสแกน QR บนจอ": "Enter the room name shown on the big screen — or scan its QR",
    "ใส่ชื่อห้องที่ขึ้นบนจอใหญ่": "Enter the room name shown on the big screen",
    'หน้าใหม่ใช่ไหม? กดปุ่ม "จอใหญ่" (มุมขวาล่าง) เพื่อเริ่มห้อง': 'New here? Tap "Big screen" (bottom-right) to start a room',

    // หน้าผู้ฟัง
    "วางลิงก์ YouTube หรือพิมพ์ชื่อเพลง": "Paste a YouTube link or type a song name",
    "ลิงก์จะเข้าคิวทันที": "Links go straight to the queue",
    "ชื่อเพลงจะค้นจาก YouTube ให้เลือก": "Names are searched on YouTube for you to pick",
    "เล่นตามลำดับที่เพิ่มเข้ามา": "Songs play in the order they were added",
    "ผู้ดูแลปิดรับเพลงชั่วคราว": "Admin stopped accepting songs temporarily",
    "วิดีโอที่จำกัดอายุจะไม่สามารถเล่นได้": "Age-restricted videos cannot be played",
    "วิธีเพิ่มเพลง": "How to add songs",
    "ค้นหาเพลง": "Search the song",
    "ค้นหาเพลงในแอป YouTube": "Search in the YouTube app",
    "เปิดแอป YouTube แล้วค้นหาเพลงที่ต้องการ": "Open YouTube and search for your song",
    "แตะปุ่มแชร์": "Tap the share button",
    "แตะปุ่มแชร์ใต้วิดีโอ": "Tap the share button under the video",
    "ที่หน้าวิดีโอ แตะปุ่มแชร์ (ลูกศร) ในแถวปุ่มใต้คลิป": "On the video page, tap the share button (arrow) in the row under the clip",
    "คัดลอกลิงก์": "Copy link",
    "เลือกคัดลอกลิงก์ในหน้าแชร์": "Choose Copy link in the share sheet",
    'กด "คัดลอกลิงก์" แล้วกลับมาวางในช่องด้านบน แล้วกดปุ่ม เพิ่ม': 'Tap "Copy link", then paste it in the box above and hit Add',
    "หรือพิมพ์ชื่อเพลงในช่องด้านบน แล้วเลือกจากผลค้นหาก็ได้": "Or type the song name in the box above and pick from the results",
    "ไม่ต้องเปิดแอปอื่นเลย": "No need to open other apps",
    "กำลังเล่นบนจอใหญ่": "Playing on the big screen",
    "คิวถัดไป": "Up next",
    "กำลังเล่น": "Playing",
    "หยุดอยู่": "Paused",
    "ยังไม่มีจอใหญ่": "No big screen",
    "ยังไม่มีจอใหญ่ เพลงจะรออยู่ในคิว": "No big screen yet — songs will wait in the queue",
    "ยังไม่มีเพลงในตอนนี้": "No song right now",
    "คิวว่าง": "Queue is empty",
    "เพลง": "songs",
    "ของคุณ": "yours",
    "ออนไลน์": "online",
    "สด": "LIVE",
    "กำลังค้นใน YouTube…": "Searching YouTube…",
    "ไม่เจอเพลง ลองชื่ออื่นดูนะ": "Nothing found — try another name",

    // หน้าจอใหญ่
    'อุปกรณ์นี้จะเป็น "จอใหญ่" ทุกคนจะเพิ่มเพลงมาขึ้นที่นี่': "This device becomes the big screen — everyone adds songs to it",
    "เปิดห้อง": "Open room",
    "เปิดห้องใหม่": "Open a new room",
    "สามารถเพิ่มเพลงได้ที่": "Add songs at",
    "โดยไม่ต้องใช้รหัส": "no password needed",
    "สแกนเพื่อเพิ่มเพลง": "Scan to add songs",
    "ชื่อห้อง:": "Room:",
    "ยังไม่มีเพลง": "Nothing playing",
    "ยังไม่มีเพลง  ให้ทุกคนเพิ่มเพลงเข้ามา": "No songs yet — let everyone add some",
    "แตะเพื่อเล่น": "Tap to play",
    "กำลังลองเล่นอีกครั้ง": "Trying to play again",

    // ข้อความสถานะ/ข้อความแจ้ง
    "น่า": "",
    "หยุดรับเพลงชั่วคราว? (คิวเดิมยังอยู่)": "Stop accepting songs temporarily? (the queue stays)",
    "ล้างคิวทั้งหมดของห้องนี้?": "Clear the entire queue of this room?",
    "ล้างคิวเพลงทั้งหมดใช่ไหม?": "Delete all queued songs?",
    "ล้างคิวทั้งหมดใช่ไหม?": "Clear the whole queue?",
    "ถูกปิดแล้ว": "is closed",
    "ถูกปิดแล้ว สร้างห้องใหม่ด้วยชื่อห้องเดิมได้เลย": "is closed — you can create a new room with the same name",
    "ถูกผู้ดูแลปิดแล้ว": "was closed by the admin",
    "ปิดแล้ว (จอใหญ่ไม่อยู่นานเกิน 5 นาที)": "closed (big screen away for more than 5 minutes)",
    "ไม่มีห้อง": "No room named",
    "ลองเช็กชื่อห้องอีกที": "check the room name again",
    "ห้อง": "Room",
    "เพิ่มเพลงแล้ว": "Song added",
    "ข้ามแล้ว": "Skipped",
    "ลบออกจากคิวแล้ว": "Removed from queue",
    "ล้างคิวแล้ว": "Queue cleared",
    "เป็นผู้ดูแลห้องนี้แล้ว": "You are now admin of this room",
    "ไม่สามารถเล่นวีดีโอได้": "This video can't be played",
    "สิทธิ์ผู้ดูแลหมดอายุ": "Admin access expired",
    "หยุดรับเพลงแล้ว": "Stopped accepting songs",
    "เปิดรับเพลงแล้ว": "Now accepting songs",
    "ห้องปิดรับเพลงชั่วคราว": "Room is not accepting songs right now",
    "ปิดห้องแล้ว": "Room closed",
    "เกิดข้อผิดพลาด": "Something went wrong",
    "ลองอีกครั้งในอีกสักครู่": "Try again in a moment",
    "ห้องถูกปิดแล้ว": "Room is closed",
    "ห้องนี้ถูกปิดแล้ว": "This room is closed",
    "ห้องนี้หมดอายุแล้ว เปิดห้องใหม่ด้วยชื่อเดิมได้เลย": "This room has expired. Open a new room with the same name",
    "หมดอายุหรือถูกปิดแล้ว กำลังกลับไปเมนูหลัก": "has expired or was closed. Returning to the main menu",
    "เปิดห้องแล้ว อย่าลืมรหัสห้องที่ตั้งไว้นะ": "Room opened — remember the password you set",
    "เริ่มใหม่ตั้งแต่ต้น": "Restarted from the beginning",
    "ความดัง": "Volume",
    "กด Esc หรือ F11 เพื่อออกจากเต็มจอ": "Press Esc or F11 to exit fullscreen",
    "โหลดตัวเล่น YouTube ไม่สำเร็จ": "Failed to load the YouTube player",
    "ใช้ตัวเล่นแบบง่าย ควบคุมด้วยปุ่มของ YouTube เอง": "Basic player mode — use YouTube's own controls",
    "เคล็ดลับ: ใช้ HTTPS เพื่อให้เล่นอัตโนมัติลื่น ๆ": "Tip: use HTTPS for smooth autoplay",

    // ข้อความแจ้งจากระบบ (server)
    "ไม่พบห้องชื่อนี้": "Room not found",
    "มีคนแย่งจอไป": "Someone took over the big screen",
    "ตกลง": "OK",
    "ออกจากโหมดผู้ดูแลแล้ว": "Exited admin mode",
    "รหัสห้องไม่ถูกต้อง": "Wrong room password",
    "ห้องนี้มีจอใหญ่อยู่แล้ว": "This room already has a big screen",
    "ห้องนี้มีจอใหญ่อยู่แล้ว จะให้เครื่องนี้ยึดจอแทนไหม?": "This room already has a big screen — take it over with this device?",
    "ยึดจอใหญ่ของห้องนี้แทน": "Take over this room's big screen",
    "ใส่ชื่อห้องก่อน": "Enter a room name first",
    "ใส่รหัสห้องก่อน (ถ้าเป็นห้องใหม่ ตั้งเองได้เลย)": "Enter the room password first (for a new room, pick your own)",
    "ยึดห้องไม่สำเร็จ": "Could not claim the room",
    "เซสชันหมดอายุ  ใส่รหัสห้องอีกครั้ง": "Session expired  enter the room password again",
    "ชื่อห้องใช้ได้ 1-40 ตัวอักษร ห้ามมีอักขระพัง URL เช่น / ? # % & = + : ; \" < > | และห้ามเป็นจุดล้วน":
      "Room name: 1–40 characters, no URL-breaking characters like / ? # % & = + : ; \" < > | and not dots only",
    "ต้องตั้งรหัสผ่าน": "You must set a password",
    "คิวเต็มแล้ว": "Queue is full",
    "ไม่รู้จักลิงก์ YouTube นี้": "Unrecognized YouTube link",
    "ไม่มีเพลงให้เพิ่ม": "Nothing to add",
    "เฉพาะจอใหญ่หรือผู้ดูแลเท่านั้น": "Big screen or admin only",
    "ไม่พบเพลงนี้ในคิว": "Song not in queue",
    "ลบได้เฉพาะเพลงของตัวเองเท่านั้น": "You can only delete your own songs",
    "ยังไม่มีเพลงกำลังเล่นอยู่": "Nothing is playing",
    "เพลงนั้นไม่ได้กำลังเล่น": "That song is not playing",
    "ข้ามได้เฉพาะเจ้าของเพลง จอใหญ่ หรือผู้ดูแลเท่านั้น": "Only the song owner, big screen, or admin can skip",
    "ไม่รู้จักคำสั่งนี้": "Unknown command",
    "โทเคนผู้ดูแลไม่ถูกต้อง": "Invalid admin token",
    "ไม่ใช่จอใหญ่ของห้องนี้": "Not the big screen of this room",
  };

  function t(s) {
    if (LANG === "th" || typeof s !== "string") return s;
    return Object.prototype.hasOwnProperty.call(MAP, s) ? MAP[s] : s;
  }

  function translateTree(root) {
    if (!root) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const n of nodes) {
      const parent = n.parentElement;
      if (!parent) continue;
      const tag = parent.tagName;
      if (tag === "SCRIPT" || tag === "STYLE") continue;
      const val = n.nodeValue;
      if (!val || !val.trim()) continue;
      const lead = val.match(/^\s*/)[0];
      const trail = val.match(/\s*$/)[0];
      const core = val.trim();
      const mapped = t(core);
      if (mapped !== core) n.nodeValue = lead + mapped + trail;
    }
    root.querySelectorAll ? root.querySelectorAll("input[placeholder], textarea[placeholder]").forEach((el) => {
      const orig = el.dataset.ph || el.placeholder;
      el.dataset.ph = orig;
      el.placeholder = t(orig);
    }) : null;
  }

  function translatePage() {
    if (LANG !== "en") return;   // ไทยคือต้นฉบับ — ข้ามงานเดิน DOM ทั้งหมด (เร็วขึ้นทุกอัปเดต)
    translateTree(document.body || document.documentElement);
    if (document.title) {
      if (!window.__origTitle) window.__origTitle = document.title;
      document.title = LANG === "en" ? t(window.__origTitle) : window.__origTitle;
    }
  }

  // ---- ปุ่มเปลี่ยนภาษา: ลูกโลก + ภาษาปัจจุบัน + ตัว v/^ ----
  function injectSwitcher() {
    if (document.getElementById("langSw")) return;
    const wrap = document.createElement("div");
    wrap.className = "langsw";
    wrap.id = "langSw";
    wrap.innerHTML =
      '<button class="langbtn" type="button" id="langBtn">' +
      '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17"/><path d="M12 3.5c2.3 2.4 3.5 5.3 3.5 8.5S14.3 18.1 12 20.5c-2.3-2.4-3.5-5.3-3.5-8.5S9.7 5.9 12 3.5z"/></svg>' +
      '<svg class="ic chev" viewBox="0 0 24 24"><path d="M6 9.5l6 6 6-6"/></svg>' +
      "</button>" +
      '<div class="langmenu hidden" id="langMenu">' +
      '<button type="button" data-lang="th">ไทย' + (LANG === "th" ? " ✓" : "") + "</button>" +
      '<button type="button" data-lang="en">English' + (LANG === "en" ? " ✓" : "") + "</button>" +
      "</div>";
    // ถ้ามี slot ในหัวหน้า (หน้าคิวเพลง) ให้ฝังในแถว, ไม่งั้นลอยมุมขวาบนตามปกติ
    const slot = document.getElementById("langSlot");
    if (slot) {
      wrap.classList.add("inline");
      slot.appendChild(wrap);
    } else {
      document.body.appendChild(wrap);
    }

    const menu = document.getElementById("langMenu");
    const btn = document.getElementById("langBtn");
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = menu.classList.toggle("hidden") === false;
      wrap.classList.toggle("open", open); // หมุนตัว v -> ^
    });
    menu.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-lang]");
      if (!b) return;
      try { localStorage.setItem(LS_KEY, b.dataset.lang); } catch (_) {}
      location.reload();
    });
    document.addEventListener("click", (e) => {
      if (!wrap.contains(e.target)) {
        menu.classList.add("hidden");
        wrap.classList.remove("open");
      }
    });
  }

  document.documentElement.lang = LANG === "en" ? "en" : "th";

  function start() {
    injectSwitcher();
    translatePage();
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }

  window.WMLang = LANG;
  window.t = t;
  window.translatePage = translatePage;
})();
