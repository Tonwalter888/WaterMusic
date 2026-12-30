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
| **Karaoke lyrics** | Looks up synchronized lyrics from multiple catalogs, displays them over the host video, and links the source. See [provider and attribution notes](docs/lyrics-providers.md). |
| **Security** | Encrypted room storage and QR invitations, salted scrypt passwords, role-specific HttpOnly cookies, and rate-limited sign-in |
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
- A reverse proxy with **HTTPS** in front (e.g. [Caddy](https://caddyserver.com/) or
  Nginx). Browser sessions use Secure cookies.

### Installation & Run

```bash
git clone https://github.com/your-username/WaterMusic.git
cd WaterMusic
python3 -m venv .venv && source .venv/bin/activate   # optional but recommended
pip install -r requirements.txt

# The backend listens on 127.0.0.1:8080; point the browser at the HTTPS proxy.
WATERMUSIC_PUBLIC_URL=https://music.example.com python3 server.py
```

Server environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `WATERMUSIC_HOST` | `127.0.0.1` | Bind address (keep on localhost and put a reverse proxy in front for production) |
| `WATERMUSIC_PORT` | `8080` | Bind port |
| `WATERMUSIC_PUBLIC_URL` | `http://localhost:<port>` | Set to the browser-facing HTTPS origin, including its port if needed |
| `WATERMUSIC_BASE` | empty | Optional path prefix for generated join links |
| `WATERMUSIC_YOUTUBE_API_KEY` | unset | Server-side YouTube Data API key for batch age checks. When unset, WaterMusic checks public video metadata. |

During upgrades, the previous variable names still work if their `WATERMUSIC_` replacements are unset.

`rooms.json` is an authenticated, encrypted snapshot (Fernet, mode `0600`), written
atomically. On first startup, an existing plaintext snapshot is migrated in place;
older Host and Admin sessions must sign in again. Room passwords, queues, and
Guest identities survive the migration. A missing key or an unreadable snapshot
stops startup without replacing the data.

The room snapshot and QR invitations use separate keys under
`$XDG_STATE_HOME/watermusic/` (default `~/.local/state/watermusic/`). Keep protected
backups of the keys with any backup of the encrypted data. The key filenames
depend on the installation directory, so use the matching keys when restoring elsewhere.

Example **Caddy** snippet to host it publicly:

```caddy
music.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

For local browser testing, use `https://localhost:8443` in place of the public
domain and set `WATERMUSIC_PUBLIC_URL=https://localhost:8443`. Add `tls internal`
to that Caddy site and trust its local CA in the test browser.

### How to use

#### 1. Big screen (Host)
1. Open `https://your-domain/host/<room-name>` on the TV/laptop that will show the video.
2. Enter a **room name** (e.g. `ปาร์ตี้`) and a **password** (used to take the screen back or log in as admin) → press **เปิดห้อง / Open room**.
3. A QR code, join URL, and six-digit guest PIN appear on screen. Keep them visible for your guests.

#### 2. Guest (phone)
1. Scan the QR code and enter a nickname, or type the room name and enter both a nickname and the guest PIN.
2. **Paste a YouTube link** to add it, or **type a song name** and tap a search result.
   Videos that YouTube confirms are age-restricted are hidden from search and cannot be added.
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

POST requests use JSON from the site's own origin (up to 16 KiB). API sessions
use cookies. For shared queue and staff actions, send `role: "host"` or
`role: "admin"`; Host actions also include the `hostSession` generation from
claim/check. This ID pins the request to the current big screen and cannot
authenticate on its own.

- `GET  /wm/qr.svg?data=…` — QR code (SVG)
- `GET  /wm/search?room=…&q=…` — YouTube search results for joined listeners
- `GET  /wm/lyrics?room=…&hostSession=…` — synchronized lyrics for the current track (Host only); add `sources=1` to request provider candidates
- `POST /wm/guest/join` `{room, nickname, pin | invite}` — join and receive a guest session cookie
- `POST /wm/guest/nickname` `{room, nickname}` / `POST /wm/guest/leave` `{room}` — manage the guest session
- `GET  /wm/room?room=…` — room state (401 = join required, 404 = not found, 410 = closed)
- `GET  /wm/events?role=…&room=…` — authenticated SSE; include `hostSession` for role `host`
- `POST /wm/add` `{room, role, url | videoId}` — add a song (role defaults to `guest`)
- `POST /wm/remove` / `POST /wm/skip` — remove/skip a song
- `POST /wm/host/claim` `{room, password, force}` — claim the big screen (creates the room)
- `POST /wm/host/invite` `{room, hostSession}` — get the guest PIN and QR as the authenticated host
- `POST /wm/host/song-limit` `{room, role, limit}` — set the waiting-song limit per listener (Host or Admin)
- `POST /wm/host/move|clear|pos|cmd` — queue tools + playback sync/commands
- `GET  /wm/host/check?room=…` — verify a big-screen cookie and obtain the current `hostSession`
- `POST /wm/admin/login` `{room, password}` / `POST /wm/admin/logout` `{room}` — start or revoke an Admin session
- `POST /wm/admin/close` `{room, role}` — close the room as Host or Admin

### Project layout

```
WaterMusic/
├── server.py           # stdlib HTTP server: rooms, queue, admin, SSE, YouTube search, QR
├── lyrics_service.py   # multilingual synchronized lyrics lookup and parsing
├── docs/
│   └── lyrics-providers.md
├── rooms.json          # encrypted runtime state (auto-created, permission 0600)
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
- Host, Admin, and Guest credentials stay in separate **Secure, HttpOnly, SameSite=Strict**
  cookies and expire server-side after 14 days. Only SHA-256 hashes are kept
  server-side. Guest/Admin logout and Host takeover revoke the affected credentials,
  including open streams.
- Brute-force protection: 5 failed password attempts within 40 seconds locks the room's
  password field briefly (counted globally across the room's clients, not per-IP).
- The browser's content policy restricts executable scripts, images, and frames to the
  app and the YouTube resources it needs. YouTube playback still connects to YouTube.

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
| **เนื้อเพลงคาราโอเกะ** | ค้นเนื้อเพลงที่ซิงก์จากหลายแหล่ง แสดงบนวิดีโอจอใหญ่ และลิงก์เครดิตแหล่งที่มา ดู [คู่มือแหล่งข้อมูลและเครดิต](docs/lyrics-providers.md) |
| **ความปลอดภัย** | เข้ารหัสไฟล์ห้องและคำเชิญ QR, แฮชรหัสผ่านด้วย salt + scrypt, แยกคุกกี้ HttpOnly ตามบทบาท และจำกัดการลองรหัส |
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
- ใช้ reverse proxy + **HTTPS** ด้านหน้า (เช่น [Caddy](https://caddyserver.com/) หรือ Nginx)
  เพราะเซสชันในเบราว์เซอร์ใช้คุกกี้ Secure

### ติดตั้งและเริ่มใช้งาน

```bash
git clone https://github.com/your-username/WaterMusic.git
cd WaterMusic
python3 -m venv .venv && source .venv/bin/activate   # ไม่บังคับ แต่แนะนำ
pip install -r requirements.txt

# เซิร์ฟเวอร์ฟังที่ 127.0.0.1:8080 ส่วนเบราว์เซอร์เข้า HTTPS ผ่าน reverse proxy
WATERMUSIC_PUBLIC_URL=https://music.example.com python3 server.py
```

ตัวแปรสภาพแวดล้อมของเซิร์ฟเวอร์:

| ตัวแปร | ค่าเริ่มต้น | ความหมาย |
| --- | --- | --- |
| `WATERMUSIC_HOST` | `127.0.0.1` | แอดเดรสที่ bind (แนะนำให้ bind localhost ไว้ แล้วใช้ reverse proxy ด้านหน้าสำหรับ production) |
| `WATERMUSIC_PORT` | `8080` | พอร์ต |
| `WATERMUSIC_PUBLIC_URL` | `http://localhost:<พอร์ต>` | ตั้งเป็น HTTPS origin ที่เบราว์เซอร์ใช้จริง รวมพอร์ตถ้ามี |
| `WATERMUSIC_BASE` | ว่าง | คำนำหน้าพาธสำหรับลิงก์เข้าห้องที่ระบบสร้าง |
| `WATERMUSIC_YOUTUBE_API_KEY` | ไม่ได้ตั้ง | คีย์ YouTube Data API ฝั่งเซิร์ฟเวอร์สำหรับตรวจหลายคลิปพร้อมกัน หากไม่ตั้ง ระบบจะใช้ข้อมูลสาธารณะของวิดีโอ |

ระหว่างอัปเกรด ยังใช้ชื่อตัวแปรเดิมได้หากยังไม่ได้ตั้งตัวแปร `WATERMUSIC_` ที่ตรงกัน

เซิร์ฟเวอร์เข้ารหัสและตรวจสอบความถูกต้องของ `rooms.json` ด้วย Fernet แล้วเขียนไฟล์แบบอะตอมมิกด้วยสิทธิ์ `0600`
เมื่ออัปเกรด ระบบจะแปลงไฟล์เดิมให้โดยเก็บรหัสห้อง คิว และตัวตนผู้ฟังไว้ ส่วน Host และผู้ดูแลที่มีเซสชันเก่าต้องเข้าด้วยรหัสอีกครั้ง
หากไฟล์เสียหายหรือไม่พบกุญแจ ระบบจะหยุดตอนเปิดเซิร์ฟเวอร์โดยไม่เขียนทับข้อมูล

กุญแจเข้ารหัสไฟล์ห้องและคำเชิญ QR แยกกัน เก็บไว้ใน `$XDG_STATE_HOME/watermusic/`
(ค่าเริ่มต้น `~/.local/state/watermusic/`) ควรสำรองกุญแจอย่างปลอดภัยควบคู่กับข้อมูลที่เข้ารหัส
ชื่อไฟล์กุญแจขึ้นอยู่กับโฟลเดอร์ที่ติดตั้ง หากย้ายที่ติดตั้งต้องใช้กุญแจคู่เดิมในการกู้ข้อมูล

ตัวอย่าง **Caddy** สำหรับโฮสต์ขึ้นจริง:

```caddy
music.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

หากทดสอบบนเครื่อง ให้ใช้ `https://localhost:8443` แทนโดเมน ตั้ง
`WATERMUSIC_PUBLIC_URL=https://localhost:8443` เพิ่ม `tls internal` ให้เว็บนั้นใน Caddy
และให้เบราว์เซอร์ทดสอบเชื่อถือ CA ในเครื่อง

### วิธีใช้งาน

#### 1. จอใหญ่ (Host)
1. เปิด `https://โดเมนของคุณ/host/<ชื่อห้อง>` บนทีวี/คอมพิวเตอร์ที่จะใช้เป็นจอบนใหญ่
2. ใส่ **ชื่อห้อง** (เช่น `ปาร์ตี้`) และ **รหัสผ่าน** (ใช้สำหรับยึดจอคืน หรือเข้าโหมดผู้ดูแล) → กด **เปิดห้อง**
3. ระบบแสดง **QR code, ลิงก์เข้าห้อง และรหัสผู้ฟัง 6 หลัก** บนจอ

#### 2. ผู้ฟัง (Guest, บนมือถือ)
1. สแกน QR จากจอใหญ่แล้วใส่ชื่อเล่น หรือพิมพ์ชื่อห้องที่หน้าแรกแล้วใส่ทั้งชื่อเล่นและรหัสผู้ฟัง
2. **วางลิงก์ YouTube** เพื่อเพิ่มเพลง หรือ **พิมพ์ชื่อเพลง** แล้วเลือกจากผลค้นหา
   คลิปที่ YouTube ยืนยันว่าจำกัดอายุจะไม่แสดงในผลค้นหาและเพิ่มเข้าคิวไม่ได้
3. ลบ/ข้ามได้เฉพาะเพลงของตัวเอง ทุกเพลงจะเล่นตามลำดับที่เพิ่มเข้ามา
4. ใช้ปุ่ม **⋮** ข้างชื่อห้องเพื่อเปลี่ยนภาษา เปลี่ยนชื่อเล่น หรือออกจากห้อง

#### 3. ผู้ดูแล (Admin / รีโมท)
1. ที่หน้าผู้ฟัง กดปุ่ม **ผู้ดูแล** แล้วใส่ **รหัสผ่านห้อง**
2. ใช้แถบควบคุมเพื่อ หยุด/เล่น, ข้าม, เริ่มใหม่, เพิ่ม/ลดเสียง, จัดลำดับ, ล้างคิว หรือปิดห้องทั้งหมด
3. กด **จำกัดเพลงต่อคน** บนแผงจอใหญ่หรือแผงผู้ดูแล เพื่อกำหนดจำนวนเพลงที่แต่ละคนรอในคิวได้
   ไม่นับเพลงที่กำลังเล่น ค่าเริ่มต้น `0` คือไม่จำกัดต่อคน โดยคิวรวมของห้องยังรับได้สูงสุด 300 เพลง

> ถ้าจอใหญ่ไม่ได้เชื่อมต่อเกิน 5 นาที ระบบจะปิดห้องให้เองอัตโนมัติ

### API (คำนำหน้า `/wm`)

คำขอ POST ใช้ JSON จาก origin ของเว็บเดียวกัน (ไม่เกิน 16 KiB) และใช้คุกกี้ยืนยันสิทธิ์
คำสั่งที่ใช้ร่วมกันส่ง `role: "host"` หรือ `role: "admin"` ส่วนคำสั่ง Host ส่ง `hostSession`
ที่ได้จาก claim/check ด้วย เพื่อระบุรอบของจอใหญ่ ค่านี้ใช้ยืนยันสิทธิ์ด้วยตัวเองไม่ได้

- `GET  /wm/qr.svg?data=…` — สร้าง QR code (SVG)
- `GET  /wm/search?room=…&q=…` — ผลค้นหาเพลงจาก YouTube สำหรับผู้ฟังที่เข้าห้องแล้ว
- `GET  /wm/lyrics?room=…&hostSession=…` — เนื้อเพลงที่ซิงก์กับเพลงปัจจุบัน (เฉพาะ Host); เพิ่ม `sources=1` เพื่อขอรายการจากผู้ให้บริการ
- `POST /wm/guest/join` `{room, nickname, pin | invite}` — เข้าห้องและรับคุกกี้ผู้ฟัง
- `POST /wm/guest/nickname` `{room, nickname}` / `POST /wm/guest/leave` `{room}` — จัดการเซสชันผู้ฟัง
- `GET  /wm/room?room=…` — สถานะห้อง (401 = ต้องเข้าห้องก่อน, 404 = ไม่พบ, 410 = ปิดแล้ว)
- `GET  /wm/events?role=…&room=…` — SSE สถานะสด ต้องส่ง `hostSession` สำหรับ role `host`
- `POST /wm/add` `{room, role, url | videoId}` — เพิ่มเพลงเข้าคิว (ค่าเริ่มต้นของ role คือ `guest`)
- `POST /wm/remove` / `POST /wm/skip` — ลบ/ข้ามเพลง
- `POST /wm/host/claim` `{room, password, force}` — ยึดจอใหญ่ (สร้างห้องใหม่ถ้ายังไม่มี)
- `POST /wm/host/invite` `{room, hostSession}` — รับรหัสผู้ฟังและ QR สำหรับจอใหญ่ที่ยืนยันสิทธิ์แล้ว
- `POST /wm/host/song-limit` `{room, role, limit}` — ตั้งจำนวนเพลงที่รอได้ต่อผู้ฟัง (จอใหญ่หรือผู้ดูแล)
- `POST /wm/host/move|clear|pos|cmd` — จัดการคิว + ซิงก์สถานะ/คำสั่งควบคุม
- `GET  /wm/host/check?room=…` — ตรวจสอบคุกกี้จอใหญ่และรับ `hostSession` ปัจจุบัน
- `POST /wm/admin/login` `{room, password}` / `POST /wm/admin/logout` `{room}` — เปิดหรือยกเลิกเซสชันผู้ดูแล
- `POST /wm/admin/close` `{room, role}` — ปิดห้องในฐานะจอใหญ่หรือผู้ดูแล

### โครงสร้างโปรเจกต์

```
WaterMusic/
├── server.py           # เซิร์ฟเวอร์ Python (stdlib): ห้อง, คิว, ผู้ดูแล, SSE, ค้นหา YouTube, QR
├── lyrics_service.py   # ค้นหาและแปลงเนื้อเพลงหลายภาษาแบบซิงก์
├── docs/
│   └── lyrics-providers.md
├── rooms.json          # สถานะเข้ารหัส (สร้างอัตโนมัติ สิทธิ์ 0600)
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
- คุกกี้จอใหญ่ ผู้ดูแล และผู้ฟังแยกกัน ใช้ **Secure / HttpOnly / SameSite=Strict** เซิร์ฟเวอร์เก็บโทเคนเป็น SHA-256 hash
  และกำหนดให้หมดอายุใน 14 วัน การออกจากระบบของผู้ฟังหรือผู้ดูแลและการยึดจอเพิกถอนสิทธิ์ที่เกี่ยวข้อง รวมถึง SSE ที่เปิดอยู่
- กันเดาสุ่มรหัส: กรอกรหัสผิด 5 ครั้งภายใน 40 วินาที จะถูกหน่วงไว้ชั่วคราว (นับรวมทั้งระบบต่อห้อง ไม่แยกราย IP)
- นโยบายความปลอดภัยของเบราว์เซอร์จำกัดสคริปต์ รูปภาพ และเฟรม ให้โหลดจากเว็บและแหล่ง YouTube ที่จำเป็น

### สัญญาอนุญาต
เผยแพร่ภายใต้ [GNU General Public License v3.0](./LICENSE) (SPDX: `GPL-3.0-or-later`)
— อ่านฉบับเต็มได้จากไฟล์ [`LICENSE`](./LICENSE) ใน repository นี้
