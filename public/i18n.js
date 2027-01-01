/* WaterMusic — ระบบสลับภาษา TH/EN (default: TH)
   แปลข้อความทั้งหน้าอัตโนมัติ + ปุ่มลูกโลก (มีตัว v/^ บอกสถานะเมนู) */
(function () {
  "use strict";

  const LS_KEY = "wm.lang";
  let LANG = "th";
  try { LANG = localStorage.getItem(LS_KEY) || "th"; } catch (_) {}
  if (LANG !== "en") LANG = "th";
  // Remove credentials stored by older releases; current sessions use HttpOnly cookies.
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("wm.hostToken.") || key.startsWith("wm.admin.")) localStorage.removeItem(key);
    }
  } catch (_) {}

  // ---- ดิกชันนารี: ไทย -> อังกฤษ (key = ข้อความไทยที่ใช้จริงในเว็บ) ----
  const MAP = {
    // ทั่วไป
    "ชื่อห้อง": "Room name",
    "ชื่อห้อง (ภาษาอังกฤษและตัวเลขเท่านั้น)": "Room name (English and numbers only)",
    "รหัสห้อง": "Room password",
    "รหัสห้อง (ถ้าเป็นห้องใหม่ ตั้งเองได้เลย)": "Room password (for a new room, pick your own)",
    "เข้าห้อง": "Join room",
    "เข้า": "Enter",
    "สร้าง": "Create",
    "สร้างห้อง": "Create room",
    "จอใหญ่": "Big screen",
    "ออกห้อง": "Leave room",
    "ออกจากห้อง": "Leave room",
    "ตัวเลือกห้อง": "Room options",
    "เปลี่ยนภาษา": "Change language",
    "เปลี่ยนชื่อเล่น": "Change nickname",
    "ชื่อเล่น": "Nickname",
    "บันทึก": "Save",
    "ยกเลิก": "Cancel",
    "บันทึกชื่อเล่นแล้ว": "Nickname saved",
    "รหัสเข้าห้อง": "Join PIN",
    "เพิ่มโดย:": "Added by:",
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
    "ล้าง": "Clear",
    "ปิด": "Close",
    "ปิดห้อง": "Close room",
    "หยุดรับเพลง": "Stop accepting songs",
    "เปิดรับเพลง": "Resume accepting songs",
    "จำกัดเพลงต่อคน": "Song limit per listener",
    "เนื้อเพลง": "Lyrics",
    "เปิดเนื้อเพลง": "Show lyrics",
    "ปิดเนื้อเพลง": "Hide lyrics",
    "กำลังหาเนื้อเพลง…": "Looking for lyrics…",
    "ไม่พบเนื้อเพลงที่ซิงก์กับคลิปนี้": "No synchronized lyrics found for this video",
    "เนื้อเพลงจาก": "Lyrics from",
    "จำนวนเพลงที่รอได้ต่อคน": "Maximum waiting songs per listener",
    "0 = ไม่จำกัดต่อคน ไม่นับเพลงที่กำลังเล่น": "0 = unlimited per listener, and the current song does not count.",
    "ปรับลิมิตเป็น {limit} เพลงต่อคนแล้ว": "Song limit per listener set to {limit}",
    "ตั้งเป็นไม่จำกัดเพลงต่อคนแล้ว": "Song limit per listener set to unlimited",
    "ขึ้น": "Up",
    "ลง": "Down",
    "ลบ": "Delete",
    "เพิ่ม": "Add",
    "แสดง": "Show",
    "ซ่อน": "Hide",
    "ผู้ฟัง": "Listener",
    "ต้องการเป็นผู้ฟังหรือจอใหญ่?": "Listener or big screen?",
    "ย้อนกลับ": "Back",
    "ลบเพลงนี้ออกจากคิว?": "Remove this song from the queue?",

    // หน้าแรก
    "ใส่ชื่อห้องที่ขึ้นบนจอใหญ่ หรือสแกน QR บนจอ": "Enter the room name shown on the big screen — or scan its QR",
    "ใส่ชื่อห้องที่ขึ้นบนจอใหญ่": "Enter the room name shown on the big screen",
    'หน้าใหม่ใช่ไหม? กดปุ่ม "จอใหญ่" (มุมขวาล่าง) เพื่อเริ่มห้อง': 'New here? Tap "Big screen" (bottom-right) to start a room',

    // หน้าผู้ฟัง
    "วางลิงก์ YouTube หรือพิมพ์ชื่อเพลง": "Paste a YouTube link or type a song name",
    "ลิงก์ YouTube จะถูกเพิ่มเข้าคิวทันที": "YouTube links are added to the queue right away.",
    "ค้นหาชื่อเพลงบน YouTube แล้วเลือกผลลัพธ์ที่ต้องการ": "Search YouTube by song title, then choose a result.",
    "เพลงจะเล่นตามลำดับที่เพิ่มเข้าคิว": "Songs play in the order they’re added.",
    "ผู้ดูแลปิดรับเพลงชั่วคราว": "Admin stopped accepting songs temporarily",
    "วิดีโอที่จำกัดอายุและวิดีโอที่ไม่ใช่เพลงจะเล่นไม่ได้": "Age-restricted and non-music videos cannot be played.",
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
    "พิมพ์ชื่อเพลงด้านบน แล้วเลือกจากผลค้นหา": "Search for a song above, choose a result,",
    "เพิ่มเพลงได้โดยไม่ต้องออกจากหน้านี้": "and add songs without leaving this page.",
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
    "ทำรายการไม่สำเร็จ": "Action failed",

    // หน้าจอใหญ่
    'อุปกรณ์นี้จะเป็น "จอใหญ่" ทุกคนจะเพิ่มเพลงมาขึ้นที่นี่': "This device becomes the big screen, everyone adds songs to it",
    "เปิดห้อง": "Open room",
    "เปิดห้องใหม่": "Open a new room",
    "สามารถเพิ่มเพลงได้ที่": "Add songs at",
    "ลิงก์สำหรับผู้ฟัง:": "Guest link:",
    "โดยไม่ต้องใช้รหัส": "no password needed",
    "สแกนเพื่อเพิ่มเพลง": "Scan to add songs",
    "ชื่อห้อง:": "Room:",
    "ยังไม่มีเพลง": "Nothing playing",
    "ยังไม่มีเพลง  ให้ทุกคนเพิ่มเพลงเข้ามา": "No songs yet, let everyone add some",
    "แตะเพื่อเล่น": "Tap to play",
    "แตะเพื่อเปิดเสียง": "Tap to unmute",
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
    "ถูกจอใหญ่ปิดแล้ว": "was closed by the host",
    "ปิดแล้ว (จอใหญ่ไม่อยู่นานเกิน 5 นาที)": "closed (big screen away for more than 5 minutes)",
    "ไม่มีห้อง": "No room named",
    "ไม่พบห้อง": "Room not found",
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
    "ห้องนี้หมดอายุแล้ว สร้างห้องใหม่ด้วยชื่อเดิมได้เลย": "This room has expired. Create a new room with the same name",
    "หมดอายุหรือถูกปิดแล้ว กำลังกลับไปเมนูหลัก": "has expired or was closed. Returning to the main menu",
    "เปิดห้องแล้ว อย่าลืมรหัสห้องที่ตั้งไว้นะ": "Room opened — remember the password you set",
    "สร้างห้องแล้ว อย่าลืมรหัสห้องที่ตั้งไว้นะ": "Room created — remember the password you set",
    "เริ่มใหม่ตั้งแต่ต้น": "Restarted from the beginning",
    "ความดัง": "Volume",
    "กด Esc หรือ F11 เพื่อออกจากเต็มจอ": "Press Esc or F11 to exit fullscreen",
    "โหลดตัวเล่น YouTube ไม่สำเร็จ": "Failed to load the YouTube player",
    "โหลดรหัสเข้าห้องไม่สำเร็จ": "Could not load the join PIN or QR code",
    "ใช้ตัวเล่นแบบง่าย ควบคุมด้วยปุ่มของ YouTube เอง": "Basic player mode — use YouTube's own controls",
    "เคล็ดลับ: ใช้ HTTPS เพื่อให้เล่นอัตโนมัติลื่น ๆ": "Tip: use HTTPS for smooth autoplay",

    // ข้อความแจ้งจากระบบ (server)
    "ไม่พบห้องชื่อนี้": "Room not found",
    "มีคนแย่งจอไป": "Someone took over the big screen",
    "ตกลง": "OK",
    "ออกจากโหมดผู้ดูแลแล้ว": "Exited admin mode",
    "รหัสห้องไม่ถูกต้อง": "Wrong room password",
    "กรุณาเข้าห้องก่อน": "Join the room first",
    "กรุณาส่งข้อมูลแบบ JSON": "Send the request as JSON",
    "ไม่อนุญาตคำขอจากเว็บไซต์อื่น": "Requests from other sites are not allowed",
    "ข้อมูลคำขอไม่ถูกต้อง": "Invalid request",
    "ข้อมูลคำขอใหญ่เกินไป": "Request is too large",
    "รหัสเข้าห้องไม่ถูกต้อง": "Incorrect join PIN",
    "คำเชิญไม่ถูกต้องหรือหมดอายุแล้ว": "This invitation is invalid or has expired",
    "ใส่ชื่อเล่น 1–24 ตัวอักษร": "Enter a nickname of 1–24 characters",
    "ชื่อเล่นนี้มีคนใช้แล้ว": "This nickname is already taken",
    "เบราว์เซอร์ไม่สามารถจดจำการเข้าห้องได้": "The browser could not save your room session",
    "ห้องนี้มีจอใหญ่อยู่แล้ว": "This room already has a big screen",
    "ห้องนี้มีจอใหญ่อยู่แล้ว จะให้เครื่องนี้ยึดจอแทนไหม?": "This room already has a big screen — take it over with this device?",
    "ยึดจอใหญ่ของห้องนี้แทน": "Take over this room's big screen",
    "ใส่ชื่อห้องก่อน": "Enter a room name first",
    "ใส่รหัสห้องก่อน (ถ้าเป็นห้องใหม่ ตั้งเองได้เลย)": "Enter the room password first (for a new room, pick your own)",
    "ยึดห้องไม่สำเร็จ": "Could not claim the room",
    "เซสชันหมดอายุ  ใส่รหัสห้องอีกครั้ง": "Session expired  enter the room password again",
    "ชื่อห้องต้องใช้ตัวอักษรภาษาอังกฤษและตัวเลข 1-40 ตัวเท่านั้น":
      "Room name must use English letters and numbers only (1–40 characters)",
    "ต้องตั้งรหัสผ่าน": "You must set a password",
    "คิวเต็มแล้ว": "Queue is full",
    "คุณมีเพลงรอในคิวถึงลิมิตแล้ว": "You've reached your limit for songs waiting in the queue",
    "ใส่จำนวนเต็มตั้งแต่ 0 ขึ้นไป": "Enter a whole number of 0 or more",
    "ไม่รู้จักลิงก์ YouTube นี้": "Unrecognized YouTube link",
    "วิดีโอนี้จำกัดอายุ": "This video is age-restricted",
    "วิดีโอนี้ไม่ใช่วิดีโอเพลง": "This is not a music video",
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
      if (!parent || parent.closest('[translate="no"]')) continue;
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

  function setLanguage(lang) {
    if (lang !== "th" && lang !== "en") return;
    try { localStorage.setItem(LS_KEY, lang); } catch (_) {}
    location.reload();
  }

  // Public-domain flags from Wikimedia Commons:
  // https://commons.wikimedia.org/wiki/File:Flag_of_Thailand.svg
  // https://commons.wikimedia.org/wiki/File:Flag_of_the_United_Kingdom_(3-5).svg
  const flagSymbols = `
    <svg class="icon-definitions" width="0" height="0" aria-hidden="true">
      <defs>
        <symbol id="i-flag-th" viewBox="0 0 9 6">
          <rect width="9" height="6" fill="#A51931"/>
          <rect y="1" width="9" height="4" fill="#F4F5F8"/>
          <rect y="2" width="9" height="2" fill="#2D2A4A"/>
        </symbol>
        <clipPath id="i-flag-en-diagonals">
          <path d="M25 15H50V30Z M25 15V30H0Z M25 15H0V0Z M25 15V0H50Z"/>
        </clipPath>
        <symbol id="i-flag-en" viewBox="0 0 50 30">
          <rect width="50" height="30" fill="#012169"/>
          <path d="M0 0L50 30M50 0L0 30" stroke="#FFF" stroke-width="6"/>
          <path d="M0 0L50 30M50 0L0 30" clip-path="url(#i-flag-en-diagonals)" stroke="#C8102E" stroke-width="4"/>
          <path d="M-1 11h22v-12h8v12h22v8h-22v12h-8v-12h-22z" fill="#C8102E" stroke="#FFF" stroke-width="2"/>
        </symbol>
      </defs>
    </svg>`;

  // ---- ปุ่มเปลี่ยนภาษามุมขวาบน ----
  function injectSwitcher() {
    if (document.getElementById("langSw")) return;
    const wrap = document.createElement("div");
    wrap.className = "langsw";
    wrap.id = "langSw";
    const languageOption = (code, name) => `
      <button type="button" data-lang="${code}" aria-pressed="${LANG === code}">
        <svg class="lang-flag" width="24" height="16" aria-hidden="true"><use href="#i-flag-${code}"></use></svg><span lang="${code}">${name}</span>
        <svg class="ic lang-check" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l4 4L19 6"/></svg>
      </button>`;
    wrap.innerHTML =
      '<button class="langbtn" type="button" id="langBtn" aria-expanded="false" aria-controls="langMenu">' +
      '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><ellipse cx="12" cy="12" rx="3.5" ry="8.5"/><path d="M3.5 12h17"/></svg>' +
      '<svg class="ic chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9.5l6 6 6-6"/></svg>' +
      "</button>" +
      '<div class="langmenu menu-motion" id="langMenu" inert>' +
      languageOption("th", "ไทย") +
      languageOption("en", "English") +
      "</div>";
    // หน้าผู้ฟังมีตัวเลือกภาษาในเมนูห้องอยู่แล้ว ให้ปุ่มนี้แสดงเฉพาะตอนอยู่หน้าเข้าห้อง
    (document.getElementById("langSlot") || document.body).appendChild(wrap);

    const menu = document.getElementById("langMenu");
    const btn = document.getElementById("langBtn");
    function setOpen(open) {
      menu.toggleAttribute("inert", !open);
      wrap.classList.toggle("open", open);
      btn.setAttribute("aria-expanded", String(open));
    }
    btn.setAttribute("aria-label", t("เปลี่ยนภาษา"));
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      setOpen(menu.hasAttribute("inert"));
    });
    menu.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-lang]");
      if (b) setLanguage(b.dataset.lang);
    });
    document.addEventListener("click", (e) => {
      if (!wrap.contains(e.target)) setOpen(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !menu.hasAttribute("inert")) {
        setOpen(false);
        btn.focus();
      }
    });
  }

  document.documentElement.lang = LANG === "en" ? "en" : "th";

  function start() {
    document.body.insertAdjacentHTML("afterbegin", flagSymbols);
    injectSwitcher();
    translatePage();
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }

  window.WMLang = LANG;
  window.setWMLang = setLanguage;
  window.t = t;
  window.translatePage = translatePage;
})();
