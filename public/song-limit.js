/* WaterMusic — ตั้งจำนวนเพลงที่รอได้ต่อผู้ฟัง */
(function () {
  window.bindSongLimitDialog = (button, getState, saveLimit) => {
    let dialog = null;
    let lastSaved = null;
    let saving = false;

    button.onclick = () => {
      const state = getState();
      if (!state || dialog || saving) return;

      const editor = document.createElement("dialog");
      dialog = editor;
      editor.className = "song-limit-dialog";
      editor.setAttribute("aria-labelledby", "songLimitTitle");
      const t = window.t;
      editor.innerHTML = `
        <h2 id="songLimitTitle">
          <svg class="ic" aria-hidden="true"><use href="#i-limit"></use></svg><span>${t("จำกัดเพลงต่อคน")}</span>
        </h2>
        <form class="room-form" autocomplete="off">
          <label for="songLimitValue">${t("จำนวนเพลงที่รอได้ต่อคน")}</label>
          <input id="songLimitValue" type="number" min="0" step="1" inputmode="numeric"
            required autofocus aria-describedby="songLimitHint">
          <p class="muted" id="songLimitHint">${t("0 = ไม่จำกัดต่อคน ไม่นับเพลงที่กำลังเล่น")}</p>
          <div class="form-error" role="alert"></div>
          <div class="song-limit-actions">
            <button class="btn ghost" type="button">${t("ยกเลิก")}</button>
            <button class="btn" type="submit">${t("บันทึก")}</button>
          </div>
        </form>`;
      const input = editor.querySelector("input");
      const error = editor.querySelector(".form-error");
      const submit = editor.querySelector('button[type="submit"]');
      // The POST reply can arrive before the event stream carries the same change.
      input.value = String(lastSaved && lastSaved.seq > state.seq ? lastSaved.songLimit : state.songLimit ?? 0);

      editor.querySelector('button[type="button"]').onclick = () => editor.close();
      editor.addEventListener("close", () => {
        editor.remove();
        dialog = null;
      });
      editor.querySelector("form").onsubmit = async (event) => {
        event.preventDefault();
        if (saving) return;
        const limit = input.valueAsNumber;
        if (!Number.isSafeInteger(limit) || limit < 0) {
          error.textContent = t("ใส่จำนวนเต็มตั้งแต่ 0 ขึ้นไป");
          return;
        }
        error.textContent = "";
        saving = true;
        input.readOnly = true;
        submit.disabled = true;
        try {
          const saved = await saveLimit(limit);
          if (editor.open) {
            lastSaved = saved;
            editor.close();
          }
        } catch (err) {
          if (editor.open) error.textContent = t(err.message);
        } finally {
          saving = false;
          input.readOnly = false;
          submit.disabled = false;
        }
      };
      document.body.appendChild(editor);
      editor.showModal();
    };

    return () => {
      lastSaved = null;
      if (dialog?.open) dialog.close();
    };
  };
})();
