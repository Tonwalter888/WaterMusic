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

  async function closeDialog(dialog) {
    if (!dialog.open || dialog.inert) return;
    dialog.inert = true;
    dialog.classList.remove("show");
    const animations = dialog.getAnimations?.() || [];
    if (animations.length) await Promise.allSettled(animations.map((animation) => animation.finished));
    if (dialog.open) dialog.close();
  }

  window.confirmRoomAction = (message, action = "ตกลง") => {
    if (confirmation) return Promise.resolve(false);
    const dialog = document.createElement("dialog");
    const t = window.t;
    const isDangerousAction = action !== "ตกลง";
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
        <button class="btn ghost" type="submit" value="cancel" autofocus><span>${t("ยกเลิก")}</span></button>
        <button class="btn${isDangerousAction ? " danger" : ""}" type="submit" value="confirm"><span>${t(action)}</span></button>
      </form>`;
    dialog.querySelector("#roomConfirmationMessage").textContent = t(message);

    return new Promise((resolve) => {
      dialog.querySelector("form").onsubmit = (event) => {
        event.preventDefault();
        if (dialog.inert) return;
        const confirmed = event.submitter?.value === "confirm";
        if (confirmed && event.submitter) {
          event.submitter.setAttribute("aria-busy", "true");
          event.submitter.classList.add("is-loading");
          event.submitter.insertAdjacentHTML(
            "afterbegin",
            '<svg class="ic wm-spinner" viewBox="0 0 24 24" aria-hidden="true">' +
              '<circle cx="12" cy="12" r="9" opacity="0.25"/>' +
              '<path d="M21 12a9 9 0 0 0-9-9"/>' +
              "</svg>"
          );
        }
        closeDialog(dialog);
        // Let the action run while the dialog animates out.
        resolve(confirmed);
      };
      dialog.addEventListener("close", () => {
        dialog.remove();
        confirmation = null;
        resolve(false);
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
    if (confirmation) closeDialog(confirmation);
  };

  window.bindSongLimitDialog = (button, getState, saveLimit, notify) => {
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
            <button class="btn ghost" type="button"><span>${t("ยกเลิก")}</span></button>
            <button class="btn" type="submit"><span>${t("บันทึก")}</span></button>
          </div>
      </form>`;
      const input = editor.querySelector("input");
      const error = editor.querySelector(".form-error");
      // The POST reply can arrive before the event stream carries the same change.
      input.value = String(lastSaved && lastSaved.seq > state.seq ? lastSaved.songLimit : state.songLimit ?? 0);

      const removeEditor = () => {
        editor.remove();
        if (dialog === editor) dialog = null;
      };
      editor.querySelector('button[type="button"]').onclick = () => closeDialog(editor);
      editor.addEventListener("close", () => {
        // A failed save can reopen the same form with the entered value.
        if (!saving && !editor.open) removeEditor();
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
        const saveBtn = editor.querySelector('button[type="submit"]');
        const closing = closeDialog(editor);
        try {
          const [saved] = await window.withButtonLoading(saveBtn, () =>
            Promise.all([saveLimit(limit), closing]),
            { onTimeout: (err) => notify?.(err.message, "err") }
          ) || [];
          if (!saved) return;
          if (dialog !== editor) return;
          lastSaved = saved;
          const message = saved.songLimit === 0
            ? t("ตั้งเป็นไม่จำกัดเพลงต่อคนแล้ว")
            : t("ปรับลิมิตเป็น {limit} เพลงต่อคนแล้ว").replace("{limit}", saved.songLimit);
          notify?.(message, "ok");
        } catch (err) {
          await closing;
          if (dialog !== editor) return;
          if (document.querySelector("dialog[open]")) {
            notify?.(err.message, "err");
            return;
          }
          error.textContent = t(err.message);
          editor.inert = false;
          openDialog(editor);
        } finally {
          saving = false;
          if (!editor.open) removeEditor();
        }
      };
      document.body.appendChild(editor);
      openDialog(editor);
    };

    return () => {
      lastSaved = null;
      const editor = dialog;
      dialog = null;
      if (editor) closeDialog(editor);
    };
  };
})();
