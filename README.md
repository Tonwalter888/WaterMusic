<p align="center">
  <img src="logo.svg" alt="WaterMusic" width="480">
</p>

> **Language:** [English](#english) · [ภาษาไทย](#ภาษาไทย)

> **หมายเหตุ:** โปรเจกต์นี้พัฒนาขึ้นโดยใช้ AI ทั้งหมด  
> **Note:** This project was developed entirely using AI.

A Music Shooter-style collaborative music system: display the **main screen** on a TV or laptop, let everyone **scan the QR code** with their phones, and add YouTube songs to a shared queue in real time.

---

<a name="english"></a>
## English

### Features

| Feature | Detail |
| --- | --- |
| **Big screen (host)** | Shows the currently playing video + a live queue on the side, with a giant QR code to scan |
| **Guest page** | Paste a YouTube link or search by name → instantly queued |
| **Admin remote control** | Pause/play, skip, restart, volume, reorder, limit songs per listener, clear, close the room — from any device |
| **Live sync** | Server-Sent Events push queue/playback state to every screen in real time |
| **Auto-advance** | Plays the queue in order; skips unplayable videos automatically |
| **Security** | Room passwords hashed with salt + scrypt (never stored in plain text); session tokens stored only as SHA-256 hashes; brute-force rate limiting; secure HttpOnly auth cookies |
| **Multilingual UI** | Thai / English, switchable in-app (auto-translated) |

### URLs

| URL | What it is |
| --- | --- |
| `/` | Landing page — enter a room key (or scan the QR on the big screen) |
| `/r/<key>` | **Guest page** — shoot songs into the queue |
| `/host/<key>` | **Big screen** — claim the room with its password, play videos, show the QR |

### Requirements

- Python **3.10+**
- [`qrcode`](https://pypi.org/project/qrcode/) and [`cryptography`](https://pypi.org/project/cryptography/)
- A reverse proxy with **HTTPS** in front (e.g. [Caddy](https://caddyserver.com/) or Nginx)
  is strongly recommended — camera QR-scanning and video autoplay work much more
  reliably over HTTPS.

### Installation & Run

```bash
git clone https://github.com/your-username/WaterMusic.git
cd WaterMusic
python3 -m venv .venv && source .venv/bin/activate   # optional but recommended
pip install -r requirements.txt

# Development / quick start (binds to 127.0.0.1:8080 by default)
python3 server.py
```

The server reads two optional environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `WATERWEB_HOST` | `127.0.0.1` | Bind address (keep on localhost and put a reverse proxy in front for production) |
| `WATERWEB_PORT` | `8080` | Bind port |

Room state is persisted to `rooms.json` in the same folder (created automatically,
written with `0600` permissions). Delete this file to reset all rooms.
The server generates its invitation encryption key under
`$XDG_STATE_HOME/watermusic/` (default `~/.local/state/watermusic/`). Keep that key private.

Example **Caddy** snippet to host it publicly:

```caddy
music.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

### How to use

#### 1. Big screen (Host)
1. Open `https://your-domain/host/<room-name>` on the TV/laptop that will show the video.
2. Enter a **room name** (e.g. `ปาร์ตี้`) and a **password** (used to take the screen back or log in as admin) → press **เปิดห้อง / Open room**.
3. A QR code, join URL, and six-digit guest PIN appear on screen. Keep them visible for your guests.

#### 2. Guest (phone)
1. Scan the QR code and enter a nickname, or type the room name and enter both a nickname and the guest PIN.
2. **Paste a YouTube link** → goes straight into the queue. **Type a song name** →
   shows YouTube search results to tap and add.
3. Your own songs can be removed or skipped; everyone's songs play in the order they were added.
4. Use **⋮** beside the room name to change language, change your nickname, or leave the room.

#### 3. Admin (remote control)
1. On the guest page, tap **ผู้ดูแล / Admin** and enter the **room password**.
2. Use the control bar to pause/play, skip, adjust volume, reorder or clear the queue,
   or close the room entirely.
3. Choose **Song limit per listener** on either the Host or Admin controls to set how many
   songs each listener can have waiting. The song currently playing does not count.
   `0` (the default) means unlimited per listener; the room still holds at most 300 waiting songs.

> If the big screen disconnects for more than 5 minutes, the room closes itself.

### API (prefix `/wm`)

- `GET  /wm/qr.svg?data=…` — QR code (SVG)
- `GET  /wm/search?q=…` — YouTube search results
- `POST /wm/guest/join` `{room, nickname, pin | invite}` — join and receive a guest session cookie
- `POST /wm/guest/nickname` `{room, nickname}` / `POST /wm/guest/leave` `{room}` — manage the guest session
- `GET  /wm/room?room=…` — room state (401 = join required, 404 = not found, 410 = closed)
- `GET  /wm/events?role=…&room=…` — authenticated SSE live state stream
- `POST /wm/add` `{room, url | videoId}` — add a song to the queue using the session
- `POST /wm/remove` / `POST /wm/skip` — remove/skip a song
- `POST /wm/host/claim` `{room, password, force}` — claim the big screen (creates the room)
- `POST /wm/host/invite` `{room, token}` — get the guest PIN and QR as the authenticated host
- `POST /wm/host/song-limit` `{room, token, limit}` — set the waiting-song limit per listener (Host or Admin)
- `POST /wm/host/move|clear|pos|cmd` — queue tools + playback sync/commands
- `GET  /wm/host/check?room&token` — verify a big-screen session
- `POST /wm/admin/login` / `POST /wm/admin/close` — admin via room password

### Project layout

```
WaterMusic/
├── server.py           # stdlib HTTP server: rooms, queue, admin, SSE, YouTube search, QR
├── rooms.json          # runtime state (auto-created, permission 0600)
├── requirements.txt
├── README.md
├── LICENSE             # GNU GPL v3
└── public/
    ├── index.html      # landing page
    ├── landing.js
    ├── guest.html      # /r/<key>    — guest page (shoot songs)
    ├── guest.js
    ├── host.html       # /host/<key> — big screen
    ├── host.js
    ├── song-limit.js   # shared song limit dialog
    ├── i18n.js         # Thai/English localization
    ├── style.css
    ├── favicon.svg
    └── guide/          # instruction images
```

### Security notes
- Room passwords are stored only as **salted scrypt hashes** — never in plain text.
- Host/session tokens are stored only as **SHA-256 hashes** — the raw token is returned
  once at login and kept in a **HttpOnly / Secure / SameSite** cookie.
- Brute-force protection: 5 failed password attempts within 40 seconds locks the room's
  password field briefly (counted globally across the room's clients, not per-IP).
- `rooms.json` is written with `0600` permissions.

### License
Released under the [GNU General Public License v3.0](./LICENSE) (SPDX: `GPL-3.0-or-later`)
— see the full [`LICENSE`](./LICENSE) file in this repository.

---

<a name="ภาษาไทย"></a>
## ภาษาไทย (Thai)

ระบบเปิดเพลงร่วมกันสไตล์ Music Shooter โดยเปิด **หน้าจอหลัก** บนทีวีหรือแล็ปท็อป ให้ทุกคนใช้มือถือ **สแกน QR Code** เพื่อเพิ่มเพลงจาก YouTube เข้าคิวเพลงร่วมกันแบบเรียลไทม์

### คุณสมบัติ

| คุณสมบัติ | รายละเอียด |
| --- | --- |
| **จอใหญ่ (host)** | แสดงวิดีโอที่กำลังเล่น + คิวสดด้านข้าง พร้อม QR ใหญ่ให้สแกน |
| **หน้าผู้ฟัง (guest)** | วางลิงก์ YouTube หรือพิมพ์ชื่อเพลง → เข้าคิวทันที |
| **รีโมทผู้ดูแล (admin)** | หยุด/เล่น, ข้าม, เริ่มใหม่, เสียง, จัดลำดับ, จำกัดเพลงต่อคน, ล้างคิว, ปิดห้อง — สั่งได้จากทุกเครื่อง |
| **ซิงก์สด** | ใช้ Server-Sent Events กระจายสถานะคิว/เพลงไปทุกหน้าจอแบบเรียลไทม์ |
| **เล่นอัตโนมัติ** | เล่นตามลำดับคิว ข้ามเพลงที่เล่นไม่ได้อัตโนมัติ |
| **ความปลอดภัย** | รหัสผ่านห้องถูกเข้ารหัสด้วย salt + scrypt (ไม่เคยเก็บรหัสผ่านจริง), โทเคนเก็บเฉพาะ SHA-256 hash, มีระบบกันเดาสุ่มรหัส, ใช้คุกกี้ HttpOnly |
| **2 ภาษา** | ไทย/อังกฤษ สลับได้ในแอป (แปลอัตโนมัติ) |

### ที่อยู่เว็บ (URL)

| URL | คืออะไร |
| --- | --- |
| `/` | หน้าแรก — ใส่ชื่อห้อง (หรือสแกน QR จากจอใหญ่) |
| `/r/<ชื่อห้อง>` | **หน้าผู้ฟัง** — เพิ่มเพลงเข้าคิว |
| `/host/<ชื่อห้อง>` | **จอใหญ่** — ยึดห้องด้วยรหัสผ่าน เล่นวิดีโอ แสดง QR |

### ความต้องการ (Requirements)

- Python **3.10+**
- [`qrcode`](https://pypi.org/project/qrcode/) และ [`cryptography`](https://pypi.org/project/cryptography/)
- แนะนำให้มี reverse proxy + **HTTPS** ด้านหน้า (เช่น [Caddy](https://caddyserver.com/) หรือ Nginx)
  เพราะการสแกน QR ด้วยกล้อง และการเล่นวิดีโออัตโนมัติ ทำงานได้เสถียรกว่าบน HTTPS

### ติดตั้งและเริ่มใช้งาน

```bash
git clone https://github.com/your-username/WaterMusic.git
cd WaterMusic
python3 -m venv .venv && source .venv/bin/activate   # ไม่บังคับ แต่แนะนำ
pip install -r requirements.txt

# รันทดสอบ/dev (ผูกพอร์ต 127.0.0.1:8080 เป็นค่าเริ่มต้น)
python3 server.py
```

เซิร์ฟเวอร์รับค่าจาก env ได้ 2 ตัวเลือก:

| ตัวแปร | ค่าเริ่มต้น | ความหมาย |
| --- | --- | --- |
| `WATERWEB_HOST` | `127.0.0.1` | แอดเดรสที่ bind (แนะนำให้ bind localhost ไว้ แล้วใช้ reverse proxy ด้านหน้าสำหรับ production) |
| `WATERWEB_PORT` | `8080` | พอร์ต |

สถานะห้องจะถูกบันทึกลงไฟล์ `rooms.json` ในโฟลเดอร์เดียวกัน (สร้างให้เองอัตโนมัติ,
เขียนด้วยสิทธิ์ `0600`) — ถ้าต้องการล้างห้องทั้งหมดให้ลบไฟล์นี้ทิ้ง
เซิร์ฟเวอร์สร้างกุญแจเข้ารหัสคำเชิญไว้ใน `$XDG_STATE_HOME/watermusic/`
(ค่าเริ่มต้น `~/.local/state/watermusic/`) ให้เก็บกุญแจนี้เป็นความลับ

ตัวอย่าง **Caddy** สำหรับโฮสต์ขึ้นจริง:

```caddy
music.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

### วิธีใช้งาน

#### 1. จอใหญ่ (Host)
1. เปิด `https://โดเมนของคุณ/host/<ชื่อห้อง>` บนทีวี/คอมพิวเตอร์ที่จะใช้เป็นจอบนใหญ่
2. ใส่ **ชื่อห้อง** (เช่น `ปาร์ตี้`) และ **รหัสผ่าน** (ใช้สำหรับยึดจอคืน หรือเข้าโหมดผู้ดูแล) → กด **เปิดห้อง**
3. ระบบแสดง **QR code, ลิงก์เข้าห้อง และรหัสผู้ฟัง 6 หลัก** บนจอ

#### 2. ผู้ฟัง (Guest, บนมือถือ)
1. สแกน QR จากจอใหญ่แล้วใส่ชื่อเล่น หรือพิมพ์ชื่อห้องที่หน้าแรกแล้วใส่ทั้งชื่อเล่นและรหัสผู้ฟัง
2. **วางลิงก์ YouTube** → เพลงเข้าคิวทันที หรือ **พิมพ์ชื่อเพลง** → เลือกจากผลค้นหา YouTube
3. ลบ/ข้ามได้เฉพาะเพลงของตัวเอง ทุกเพลงจะเล่นตามลำดับที่เพิ่มเข้ามา
4. ใช้ปุ่ม **⋮** ข้างชื่อห้องเพื่อเปลี่ยนภาษา เปลี่ยนชื่อเล่น หรือออกจากห้อง

#### 3. ผู้ดูแล (Admin / รีโมท)
1. ที่หน้าผู้ฟัง กดปุ่ม **ผู้ดูแล** แล้วใส่ **รหัสผ่านห้อง**
2. ใช้แถบควบคุมเพื่อ หยุด/เล่น, ข้าม, เริ่มใหม่, เพิ่ม/ลดเสียง, จัดลำดับ, ล้างคิว หรือปิดห้องทั้งหมด
3. กด **จำกัดเพลงต่อคน** บนแผงจอใหญ่หรือแผงผู้ดูแล เพื่อกำหนดจำนวนเพลงที่แต่ละคนรอในคิวได้
   ไม่นับเพลงที่กำลังเล่น ค่าเริ่มต้น `0` คือไม่จำกัดต่อคน โดยคิวรวมของห้องยังรับได้สูงสุด 300 เพลง

> ถ้าจอใหญ่ไม่ได้เชื่อมต่อเกิน 5 นาที ระบบจะปิดห้องให้เองอัตโนมัติ

### API (คำนำหน้า `/wm`)

- `GET  /wm/qr.svg?data=…` — สร้าง QR code (SVG)
- `GET  /wm/search?q=…` — ผลค้นหาเพลงจาก YouTube
- `POST /wm/guest/join` `{room, nickname, pin | invite}` — เข้าห้องและรับคุกกี้ผู้ฟัง
- `POST /wm/guest/nickname` `{room, nickname}` / `POST /wm/guest/leave` `{room}` — จัดการเซสชันผู้ฟัง
- `GET  /wm/room?room=…` — สถานะห้อง (401 = ต้องเข้าห้องก่อน, 404 = ไม่พบ, 410 = ปิดแล้ว)
- `GET  /wm/events?role=…&room=…` — SSE stream สถานะสดสำหรับผู้มีสิทธิ์
- `POST /wm/add` `{room, url | videoId}` — เพิ่มเพลงเข้าคิวโดยใช้เซสชัน
- `POST /wm/remove` / `POST /wm/skip` — ลบ/ข้ามเพลง
- `POST /wm/host/claim` `{room, password, force}` — ยึดจอใหญ่ (สร้างห้องใหม่ถ้ายังไม่มี)
- `POST /wm/host/invite` `{room, token}` — รับรหัสผู้ฟังและ QR สำหรับจอใหญ่ที่ยืนยันสิทธิ์แล้ว
- `POST /wm/host/song-limit` `{room, token, limit}` — ตั้งจำนวนเพลงที่รอได้ต่อผู้ฟัง (จอใหญ่หรือผู้ดูแล)
- `POST /wm/host/move|clear|pos|cmd` — จัดการคิว + ซิงก์สถานะ/คำสั่งควบคุม
- `GET  /wm/host/check?room&token` — ตรวจสอบ session ของจอใหญ่
- `POST /wm/admin/login` / `POST /wm/admin/close` — เข้า/ปิดห้องด้วยรหัสผ่านผู้ดูแล

### โครงสร้างโปรเจกต์

```
WaterMusic/
├── server.py           # เซิร์ฟเวอร์ Python (stdlib): ห้อง, คิว, ผู้ดูแล, SSE, ค้นหา YouTube, QR
├── rooms.json          # สถานะตอนรัน (สร้างอัตโนมัติ สิทธิ์ 0600)
├── requirements.txt
├── README.md
├── LICENSE             # GNU GPL v3
└── public/
    ├── index.html      # หน้าแรก
    ├── landing.js
    ├── guest.html      # /r/<ชื่อห้อง>    — หน้าผู้ฟัง
    ├── guest.js
    ├── host.html       # /host/<ชื่อห้อง> — จอใหญ่
    ├── host.js
    ├── song-limit.js   # ไดอะล็อกตั้งลิมิตเพลง
    ├── i18n.js         # ระบบภาษาไทย/อังกฤษ
    ├── style.css
    ├── favicon.svg
    └── guide/          # รูปคู่มือประกอบ
```

### หมายเหตุด้านความปลอดภัย
- รหัสผ่านห้องถูกเข้ารหัสด้วย **salted scrypt hash** — ไม่มีการเก็บรหัสผ่านเป็นตัวอักษรจริง
- โทเคน host/session เก็บเฉพาะ **SHA-256 hash** — ตัวโทเคนจริงถูกส่งมอบครั้งเดียวตอนล็อกอิน แล้วเก็บในคุกกี้ **HttpOnly / Secure / SameSite**
- กันเดาสุ่มรหัส: กรอกรหัสผิด 5 ครั้งภายใน 40 วินาที จะถูกหน่วงไว้ชั่วคราว (นับรวมทั้งระบบต่อห้อง ไม่แยกราย IP)
- ไฟล์ `rooms.json` ถูกเขียนด้วยสิทธิ์ `0600`

### สัญญาอนุญาต
เผยแพร่ภายใต้ [GNU General Public License v3.0](./LICENSE) (SPDX: `GPL-3.0-or-later`)
— อ่านฉบับเต็มได้จากไฟล์ [`LICENSE`](./LICENSE) ใน repository นี้
