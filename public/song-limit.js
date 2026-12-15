/* WaterMusic — กล่องตั้งลิมิตเพลงและกล่องยืนยันคำสั่ง */
(function () {
  let confirmation = null;

  function cancelDialog(event) {
    event.preventDefault();
    closeDialog(event.currentTarget);
  }

  function openDialog(dialog) {
    dialog.addEventListener("cancel", cancelDialog);
    dialog.showModal();
    // Establish the initial style before the transition into view.
    void dialog.offsetWidth;
    dialog.classList.add("show");
  }

  async function closeDialog(dialog, value) {
    if (!dialog.open || dialog.inert) return;
    dialog.inert = true;
    dialog.classList.remove("show");
    const animations = dialog.getAnimations?.() || [];
    if (animations.length) await Promise.allSettled(animations.map((animation) => animation.finished));
    if (dialog.open) dialog.close(value);
  }

  window.confirmRoomAction = (message) => {
    if (confirmation) return Promise.resolve(false);
    const dialog = document.createElement("dialog");
    const t = window.t;
    if (typeof dialog.showModal !== "function") return Promise.resolve(window.confirm(t(message)));

    dialog.className = "confirm-dialog dialog-motion";
    dialog.setAttribute("aria-labelledby", "roomConfirmationMessage");
    dialog.innerHTML = `
      <h2>
        <svg class="ic" viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="12" cy="12" r="9"/><path d="M12 8v5m0 3h.01"/>
        </svg>
        <span id="roomConfirmationMessage"></span>
      </h2>
      <form class="dialog-actions" method="dialog">
        <button class="btn ghost" type="submit" value="cancel" autofocus>${t("ยกเลิก")}</button>
        <button class="btn" type="submit" value="confirm">${t("ตกลง")}</button>
      </form>`;
    dialog.querySelector("#roomConfirmationMessage").textContent = t(message);
    dialog.querySelector("form").onsubmit = (event) => {
      event.preventDefault();
      closeDialog(dialog, event.submitter?.value);
    };

    return new Promise((resolve) => {
      dialog.addEventListener("close", () => {
        dialog.remove();
        confirmation = null;
        resolve(dialog.returnValue === "confirm");
      }, { once: true });
      document.body.appendChild(dialog);
      try {
        openDialog(dialog);
        confirmation = dialog;
      } catch (_) {
        dialog.remove();
        resolve(false);
      }
    });
  };

  window.cancelRoomConfirmation = () => {
    if (confirmation?.open) confirmation.close("cancel");
  };

  window.bindSongLimitDialog = (button, getState, saveLimit) => {
    let dialog = null;
    let lastSaved = null;
    let saving = false;

    button.onclick = () => {
      const state = getState();
      if (!state || dialog || saving) return;

      const editor = document.createElement("dialog");
      dialog = editor;
      editor.className = "song-limit-dialog dialog-motion";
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
          <div class="dialog-actions">
            <button class="btn ghost" type="button">${t("ยกเลิก")}</button>
            <button class="btn" type="submit">${t("บันทึก")}</button>
          </div>
        </form>`;
      const input = editor.querySelector("input");
      const error = editor.querySelector(".form-error");
      const submit = editor.querySelector('button[type="submit"]');
      // The POST reply can arrive before the event stream carries the same change.
      input.value = String(lastSaved && lastSaved.seq > state.seq ? lastSaved.songLimit : state.songLimit ?? 0);

      editor.querySelector('button[type="button"]').onclick = () => closeDialog(editor);
      editor.addEventListener("close", () => {
        editor.remove();
        dialog = null;
      });
      editor.querySelector("form").onsubmit = async (event) => {
        event.preventDefault();
        if (saving || editor.inert) return;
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
          if (editor.open && !editor.inert) {
            lastSaved = saved;
            closeDialog(editor);
          }
        } catch (err) {
          if (editor.open && !editor.inert) error.textContent = t(err.message);
        } finally {
          saving = false;
          input.readOnly = false;
          submit.disabled = false;
        }
      };
      document.body.appendChild(editor);
      openDialog(editor);
    };

    return () => {
      lastSaved = null;
      if (dialog?.open) closeDialog(dialog);
    };
  };
})();
