/* WaterMusic — shared button loading spinner with 7s timeout */
(function () {
  const SPINNER_SVG =
    '<svg class="ic wm-spinner" viewBox="0 0 24 24" aria-hidden="true">' +
    '<circle cx="12" cy="12" r="9" opacity="0.25"/>' +
    '<path d="M21 12a9 9 0 0 0-9-9"/>' +
    "</svg>";

  function startLoading(btn) {
    if (!btn || btn.dataset.wmLoading === "1") return false;
    btn.dataset.wmLoading = "1";
    btn.dataset.wmWasDisabled = btn.disabled ? "1" : "0";
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
    btn.classList.add("is-loading");

    const icon = btn.querySelector("svg.ic");
    if (icon) {
      btn._wmOrigIcon = icon;
      const tmp = document.createElement("span");
      tmp.innerHTML = SPINNER_SVG;
      const spin = tmp.firstElementChild;
      btn._wmSpinIcon = spin;
      icon.replaceWith(spin);
    } else {
      const tmp = document.createElement("span");
      tmp.innerHTML = SPINNER_SVG;
      const spin = tmp.firstElementChild;
      btn._wmSpinIcon = spin;
      btn._wmOrigIcon = null;
      btn.prepend(spin);
    }
    return true;
  }

  function stopLoading(btn, opts) {
    if (!btn || btn.dataset.wmLoading !== "1") return;
    delete btn.dataset.wmLoading;
    btn.removeAttribute("aria-busy");
    btn.classList.remove("is-loading");

    if (btn._wmSpinIcon) {
      if (btn._wmOrigIcon) btn._wmSpinIcon.replaceWith(btn._wmOrigIcon);
      else btn._wmSpinIcon.remove();
      btn._wmSpinIcon = null;
      btn._wmOrigIcon = null;
    }

    const restoreDisabled = opts && typeof opts.disabled === "boolean"
      ? opts.disabled
      : btn.dataset.wmWasDisabled === "1";
    delete btn.dataset.wmWasDisabled;
    if (btn.isConnected) btn.disabled = restoreDisabled;
  }

  /**
   * Run an async action with a spinning icon and disabled state on `btn`.
   * If `fn` does not resolve within `timeoutMs` (default 7000ms), calls
   * `onError` with a timeout error message ("ทำรายการไม่สำเร็จ").
   */
  window.withButtonLoading = async function (btn, fn, opts = {}) {
    if (!btn || btn.disabled || btn.dataset.wmLoading === "1") return;
    const timeoutMs = opts.timeoutMs ?? 7000;
    const onTimeout = opts.onTimeout;
    const keepDisabled = opts.keepDisabled;

    startLoading(btn);
    let timer = null;
    let timedOut = false;

    const timeoutPromise = new Promise((_, reject) => {
      timer = setTimeout(() => {
        timedOut = true;
        reject(new Error("ทำรายการไม่สำเร็จ"));
      }, timeoutMs);
    });

    try {
      const result = await Promise.race([Promise.resolve().then(fn), timeoutPromise]);
      clearTimeout(timer);
      return result;
    } catch (err) {
      clearTimeout(timer);
      if (timedOut) {
        if (typeof onTimeout === "function") onTimeout(err);
        return undefined;
      }
      throw err;
    } finally {
      clearTimeout(timer);
      stopLoading(btn, typeof keepDisabled === "function" ? { disabled: keepDisabled() } : undefined);
    }
  };
})();
