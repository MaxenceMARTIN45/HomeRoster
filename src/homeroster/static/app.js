/* HomeRoster: small progressive enhancements (no external library, CSP-friendly). */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));

  /* --- Translated strings, rendered by the server in <script type="application/json" id="i18n"> -------- */
  let I18N = {};
  try { I18N = JSON.parse(($("#i18n") || {}).textContent || "{}"); } catch (e) { I18N = {}; }
  const t = (key, fallback) => I18N[key] || fallback || key;
  // Same "?v=" as this script: a browser holding an older icons.svg would miss the new icons.
  const ICONS = "/static/icons.svg" + new URL(document.currentScript.src).search + "#";

  /* A readable password must be readable whole: shrink the text when the field is too narrow for it. */
  const fit = (input) => {
    input.style.fontSize = "";
    if (input.type === "password" || input.scrollWidth <= input.clientWidth) return;
    const css = getComputedStyle(input), padding = parseFloat(css.paddingLeft) + parseFloat(css.paddingRight);
    const size = parseFloat(css.fontSize) * (input.clientWidth - padding) / (input.scrollWidth - padding);
    input.style.fontSize = Math.max(10, Math.floor(size * 2 - 0.5) / 2) + "px";
  };

  /* --- Show / hide a password ----------------------------------------------------------------------- */
  $$("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById(btn.dataset.togglePassword);
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      fit(input);
      btn.querySelector("use").setAttribute("href", ICONS + (show ? "eye-off" : "eye"));
      btn.setAttribute("aria-label", show ? t("hide_password") : t("show_password"));
    });
  });

  /* --- A person's password: fetched on a click, hidden again after a while --------------------------------- */
  const SECRET_SECONDS = 30;
  $$("[data-secret]").forEach((box) => {
    const input = $("input", box), eye = $("[data-secret-show]", box), copy = $("[data-secret-copy]", box);
    const error = $("[data-secret-error]", box), dots = input.value;
    let shown = false, timer = null;
    const use = (btn, name) => btn.querySelector("use").setAttribute("href", ICONS + name);
    const display = (value) => {
      shown = value !== null;
      input.value = shown ? value : dots;
      fit(input);
      use(eye, shown ? "eye-off" : "eye");
      eye.setAttribute("aria-label", shown ? t("hide_password") : t("show_password"));
      eye.title = eye.getAttribute("aria-label");
      clearTimeout(timer);
      if (shown) timer = setTimeout(() => display(null), SECRET_SECONDS * 1000);
    };
    const read = async () => {
      if (shown) return input.value;
      const body = new FormData();
      body.append("csrf", box.dataset.csrf); body.append("app", box.dataset.app);
      error.hidden = true;
      let answer = {};
      try {
        const r = await fetch(box.dataset.secret, { method: "POST", body, credentials: "same-origin" });
        answer = await r.json();
      } catch (_) { /* signed out or offline: no JSON */ }
      if (answer.password) return answer.password;
      error.textContent = answer.error || t("load_error", "Error");
      error.hidden = false;
      return null;
    };
    eye.addEventListener("click", async () => {
      if (shown) return display(null);
      const value = await read();
      if (value !== null) display(value);
    });
    copy.addEventListener("click", async () => {
      const value = await read();
      if (value === null) return;
      try {
        await navigator.clipboard.writeText(value);
      } catch (_) {  // no clipboard over plain HTTP: show it selected so Ctrl+C copies it
        display(value);
        input.focus(); input.select();
        return;
      }
      const before = copy.title;
      use(copy, "check"); copy.title = t("copied", "Copied"); copy.setAttribute("aria-label", copy.title);
      setTimeout(() => { use(copy, "copy"); copy.title = before; copy.setAttribute("aria-label", before); }, 2000);
    });
    window.addEventListener("pagehide", () => display(null));
  });

  /* --- Selects that apply right away (language of the setup page) ------------------------------------ */
  $$("select[data-autosubmit]").forEach((select) => {
    select.addEventListener("change", () => select.form.submit());
  });

  /* --- A select that shows the matching group of fields (Settings > Services) -------------------------- */
  $$("form[data-switch]").forEach((form) => {
    const select = $("[data-switch-select]", form);
    const update = () => $$("[data-switch-panel]", form).forEach((panel) => {
      const on = panel.dataset.switchPanel === select.value;
      panel.hidden = !on;
      panel.disabled = !on;
    });
    select.addEventListener("change", update);
    update();
  });

  /* --- Generate a password that is easy to read out loud ---------------------------------------------- */
  $$("[data-generate]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      // In the language of the person who has to remember it: a code, or "#id" of the select where it is chosen.
      const from = btn.dataset.lang || "";
      const lang = from.startsWith("#") ? $(from).value : from;
      let pw;
      try {
        const r = await fetch("/password/new?lang=" + encodeURIComponent(lang), { credentials: "same-origin" });
        pw = (await r.json()).password;
      } catch (_) { return; }  // offline: the field stays as it was
      btn.dataset.generate.split(",").forEach((id) => {
        const input = document.getElementById(id.trim());
        if (input) { input.value = pw; input.type = "text"; fit(input); input.dispatchEvent(new Event("input")); }
      });
    });
  });

  /* --- Strength meter ---------------------------------------------------------------------------------- */
  const score = (pw) => {
    if (!pw) return 0;
    let s = Math.min(pw.length, 20) * 3;
    if (/[a-z]/.test(pw)) s += 8;
    if (/[A-Z]/.test(pw)) s += 8;
    if (/\d/.test(pw)) s += 8;
    if (/[^A-Za-z0-9]/.test(pw)) s += 10;
    if (new Set(pw).size < 5) s -= 30;
    if (pw.length < 10) s = Math.min(s, 30);
    return Math.max(0, Math.min(100, s));
  };
  $$("[data-strength]").forEach((bar) => {
    const input = document.getElementById(bar.dataset.strength);
    const fill = bar.querySelector("span");
    const label = document.getElementById(bar.dataset.strength + "-label");
    const update = () => {
      const s = score(input.value);
      fill.style.width = s + "%";
      fill.style.background = s < 40 ? "var(--err)" : s < 70 ? "var(--warn)" : "var(--ok)";
      if (label) label.textContent = !input.value ? "" : (s < 40 ? t("strength_weak") : s < 70 ? t("strength_fair") : t("strength_strong")) + " · ";
    };
    input.addEventListener("input", update);
    update();
  });

  /* --- Confirmation must match --------------------------------------------------------------------------- */
  $$("[data-match]").forEach((input) => {
    const other = document.getElementById(input.dataset.match);
    const msg = document.getElementById(input.id + "-msg");
    const check = () => {
      const bad = input.value && other.value !== input.value;
      input.classList.toggle("invalid", !!bad);
      if (msg) msg.classList.toggle("hidden", !bad);
    };
    input.addEventListener("input", check);
    other.addEventListener("input", check);
  });

  /* --- Live preview of the id and device name ------------------------------------------------------------ */
  const slugify = (s) => (s || "").normalize("NFKD").replace(/[̀-ͯ]/g, "")
    .replace(/[^a-zA-Z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/_+/g, "_").toLowerCase().slice(0, 32);
  const nameInput = $("#display_name"), lastInput = $("#last_name"), slugInput = $("#slug"), otherDevices = $("#other_devices");
  const deviceBoxes = $$("input[name=devices]");
  if (nameInput && slugInput) {
    // The id is first_last (the server numbers it when taken); typing one in the field overrides it
    const preview = () => {
      slugInput.placeholder = slugify(`${nameInput.value} ${lastInput ? lastInput.value : ""}`);
      const s = slugInput.value || slugInput.placeholder || t("slug_placeholder", "name");
      const devices = [...deviceBoxes.filter((b) => b.checked).map((b) => b.value), ...(otherDevices ? otherDevices.value.split(",") : [])]
        .map((d) => slugify(d).slice(0, 24)).filter(Boolean);
      $$("[data-peer-preview]").forEach((el) => { el.textContent = [...new Set(devices)].map((d) => `${s} - ${d}`).join(", ") || "—"; });
    };
    nameInput.addEventListener("input", preview);
    if (lastInput) lastInput.addEventListener("input", preview);
    slugInput.addEventListener("input", () => { slugInput.value = slugify(slugInput.value); preview(); });
    if (otherDevices) otherDevices.addEventListener("input", preview);
    deviceBoxes.forEach((b) => b.addEventListener("change", preview));
    preview();
  }

  /* --- Search in the people list ---------------------------------------------------------------------------- */
  const search = $("#search");
  if (search) {
    search.addEventListener("input", () => {
      const q = slugify(search.value);
      $$("[data-search]").forEach((row) => { row.classList.toggle("hidden", !!q && !row.dataset.search.includes(q)); });
    });
  }

  /* --- QR code dialog ---------------------------------------------------------------------------------------- */
  const dlg = $("#qr-dialog");
  const openQr = async (url, title, confUrl) => {
    if (!dlg) return;
    $("#qr-title", dlg).textContent = title || t("qr_title", "QR code");
    const box = $("#qr-content", dlg);
    box.innerHTML = '<div class="spinner"></div>';
    const dl = $("#qr-download", dlg);
    if (dl) dl.href = confUrl || "#";
    dlg.classList.remove("fullscreen");
    dlg.showModal();
    try {
      const r = await fetch(url, { credentials: "same-origin" });
      box.innerHTML = await r.text();
    } catch (e) {
      box.innerHTML = `<p class="qr-error">${t("qr_error")}</p>`;
    }
  };
  $$("[data-qr]").forEach((btn) => btn.addEventListener("click", () => openQr(btn.dataset.qr, btn.dataset.qrTitle, btn.dataset.qrConf)));
  if (dlg) {
    $$("[data-close]", dlg).forEach((b) => b.addEventListener("click", () => dlg.close()));
    const big = $("#qr-big", dlg);
    if (big) big.addEventListener("click", () => {
      const on = dlg.classList.toggle("fullscreen");
      big.querySelector("span").textContent = on ? t("qr_shrink") : t("qr_enlarge");
    });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
    const auto = document.body.dataset.openQr;
    if (auto) { const btn = $(`[data-peer-id="${CSS.escape(auto)}"]`); if (btn) btn.click(); }
  }

  /* --- Simple confirmations ------------------------------------------------------------------------------------ */
  $$("form[data-confirm]").forEach((f) => f.addEventListener("submit", (e) => {
    if (e.submitter && e.submitter.hasAttribute("data-no-confirm")) return;  // a draft or a scheduled message: nothing is sent now
    if (!confirm(f.dataset.confirm)) e.preventDefault();
  }));

  /* --- Permanent deletion: a red screen whose button only works after a 10-second countdown ---------------- */
  const ERASE_SECONDS = 10;
  $$("form[data-erase]").forEach((form) => {
    const box = document.getElementById(form.dataset.erase);
    if (!box) return;
    const go = $("#erase-go", box);
    const label = $("span", go);
    const ready = label.textContent;
    let timer = null;
    let armed = false;
    const stop = () => { clearInterval(timer); timer = null; };
    const error = $("[data-erase-error]", form);
    const submit = $("button[type=submit]", form);
    form.addEventListener("submit", async (e) => {
      const withAccounts = $("[name=delete_accounts]", form);
      if (armed) return;
      e.preventDefault();
      // The name and the code are checked first: a code typed correctly must not expire during the countdown.
      error.hidden = true;
      submit.disabled = true;
      let answer;
      try {
        const response = await fetch(form.action + "/check", { method: "POST", body: new FormData(form), credentials: "same-origin" });
        answer = await response.json();
      } catch (_) {
        answer = { ok: false, error: t("load_error", "Error") };
      }
      submit.disabled = false;
      if (!answer.ok) {
        error.textContent = answer.error;
        error.hidden = false;
        const code = $("[name=code]", form);
        if (code) { code.value = ""; code.focus(); }
        return;
      }
      $("[name=token]", form).value = answer.token;
      box.classList.toggle("keep-accounts", !!withAccounts && !withAccounts.checked);
      let left = ERASE_SECONDS;
      const tick = () => { label.textContent = t("erase_wait", "{s} s").replace("{s}", left); };
      go.disabled = true;
      tick();
      box.classList.remove("counting");
      void box.offsetWidth;  // restart the draining bar
      box.classList.add("counting");
      box.showModal();
      stop();
      timer = setInterval(() => {
        left -= 1;
        if (left > 0) return tick();
        stop();
        go.disabled = false;
        label.textContent = ready;
      }, 1000);
    });
    go.addEventListener("click", () => {
      if (go.disabled) return;
      armed = true;
      box.close();
      form.requestSubmit();
    });
    $$("[data-close]", box).forEach((b) => b.addEventListener("click", () => box.close()));
    box.addEventListener("close", () => { stop(); box.classList.remove("counting"); });
  });

  /* --- Fingerprint sign-in (WebAuthn): Windows Hello, Android screen lock, Touch ID ------------------------------ */
  // Registered before the "busy" handler: it cancels the submit until the browser has answered.
  const b64 = {
    decode: (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0)),
    encode: (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""),
  };
  const passkeyError = (form, err) => {
    const box = $("[data-passkey-error]", form.parentNode);
    if (!box) return;
    const cancelled = err && (err.name === "NotAllowedError" || err.name === "AbortError");
    $("span", box).textContent = cancelled ? t("passkey_cancelled", "Cancelled.") : t("passkey_error", "This device could not use the fingerprint.");
    box.classList.remove("hidden");
  };
  const platformReady = async () => {
    try {
      return !!window.PublicKeyCredential && window.isSecureContext &&
        await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable();
    } catch (_) { return false; }
  };

  $$("form[data-passkey-login]").forEach((form) => {
    const o = JSON.parse(form.dataset.passkeyLogin);
    let running = false;
    const run = async (auto) => {
      if (running) return;
      running = true;
      try {
        const cred = await navigator.credentials.get({ publicKey: {
          challenge: b64.decode(o.challenge), rpId: o.rpId, timeout: 60000, userVerification: "required",
          allowCredentials: [{ type: "public-key", id: b64.decode(o.credential), transports: ["internal"] }],
        } });
        form.elements.credential_id.value = b64.encode(cred.rawId);
        form.elements.client_data.value = b64.encode(cred.response.clientDataJSON);
        form.elements.authenticator_data.value = b64.encode(cred.response.authenticatorData);
        form.elements.signature.value = b64.encode(cred.response.signature);
        form.submit();
      } catch (err) {
        if (!auto) passkeyError(form, err);
        running = false;
      }
    };
    form.addEventListener("submit", (e) => { e.preventDefault(); run(false); });
    if (!window.PublicKeyCredential) { location.replace("/login/code"); return; }
    if (form.dataset.passkeyAuto === "1") run(true);
  });

  $$("form[data-passkey-register]").forEach(async (form) => {
    const o = JSON.parse(form.dataset.passkeyRegister);
    const never = $("[data-passkey-never]");
    if (localStorage.getItem("homeroster-passkey-skip") === o.rpId) { location.replace("/people"); return; }
    if (never) never.addEventListener("click", () => localStorage.setItem("homeroster-passkey-skip", o.rpId));
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const cred = await navigator.credentials.create({ publicKey: {
          challenge: b64.decode(o.challenge), timeout: 120000, attestation: "none",
          rp: { id: o.rpId, name: o.rpName },
          user: { id: b64.decode(o.userId), name: o.user, displayName: o.user },
          pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -257 }],
          authenticatorSelection: { authenticatorAttachment: "platform", userVerification: "required", residentKey: "discouraged" },
          excludeCredentials: o.exclude.map((id) => ({ type: "public-key", id: b64.decode(id), transports: ["internal"] })),
        } });
        form.elements.credential_id.value = b64.encode(cred.rawId);
        form.elements.client_data.value = b64.encode(cred.response.clientDataJSON);
        form.elements.attestation_object.value = b64.encode(cred.response.attestationObject);
        form.submit();
      } catch (err) { passkeyError(form, err); }
    });
    if (!(await platformReady())) {
      $("[data-passkey-unsupported]").classList.remove("hidden");
      $("button[type=submit]", form).disabled = true;
    }
  });

  /* --- "Busy" state on submit ------------------------------------------------------------------------------------ */
  $$("form").forEach((f) => f.addEventListener("submit", (e) => {
    if (e.defaultPrevented) return;
    const b = f.querySelector("button[type=submit]");
    if (b) { b.setAttribute("aria-busy", "true"); setTimeout(() => { b.disabled = true; }, 0); }
  }));

  /* --- Dialogs opened by a button (data-dialog="<id>"), text copied or reused --------------------------------------- */
  $$("[data-fill]").forEach((btn) => btn.addEventListener("click", () => {
    const target = document.getElementById(btn.dataset.fill), source = document.getElementById(btn.dataset.from);
    if (target && source) { target.value = source.textContent; target.focus(); }
  }));
  $$("[data-dialog]").forEach((btn) => btn.addEventListener("click", () => {
    const box = document.getElementById(btn.dataset.dialog);
    if (!box) return;
    const current = btn.closest("dialog");
    if (current && current !== box) current.close();
    box.showModal();
  }));
  $$("dialog[data-modal]").forEach((box) => {
    $$("[data-close]", box).forEach((b) => b.addEventListener("click", () => box.close()));
    box.addEventListener("click", (e) => { if (e.target === box) box.close(); });
  });
  $$("[data-copy]").forEach((btn) => btn.addEventListener("click", async () => {
    const source = document.getElementById(btn.dataset.copy), label = btn.querySelector("span");
    if (!source) return;
    try {
      await navigator.clipboard.writeText(source.textContent);
    } catch (e) {  // no clipboard over plain HTTP: select the text so Ctrl+C copies it
      const range = document.createRange(); range.selectNodeContents(source);
      const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      return;
    }
    if (label) {
      const before = label.textContent; label.textContent = t("copied", "Copied");
      setTimeout(() => { label.textContent = before; }, 2000);
    }
  }));

  /* --- 6-digit code: submit automatically ------------------------------------------------------------------------- */
  $$("input[data-autosubmit]").forEach((input) => {  // not the language selects: this would empty them
    input.addEventListener("input", () => {
      input.value = input.value.replace(/\D/g, "").slice(0, 6);
      if (input.value.length === 6) input.form.requestSubmit();
    });
  });

  /* --- Flash messages ------------------------------------------------------------------------------------------------ */
  $$(".flash .close").forEach((b) => b.addEventListener("click", () => b.closest(".flash").remove()));
  if (window.history && location.search.includes("flash=")) {
    const u = new URL(location.href); u.searchParams.delete("flash"); u.searchParams.delete("kind");
    history.replaceState(null, "", u.pathname + (u.search || "") + u.hash);
  }

  /* --- Parts loaded after the page (they wait for the services): the page itself opens at once ------------------ */
  const wireOrphans = (root) => $$("[data-orphan]", root).forEach((box) => {
    const select = $("[data-orphan-select]", box), name = $("[data-orphan-name]", box);
    const update = () => { const on = select.value === "new"; name.hidden = !on; name.disabled = !on; name.required = on; };
    select.addEventListener("change", update);
    update();
  });
  const load = async (box, url) => {
    box.setAttribute("aria-busy", "true");
    try {
      const r = await fetch(url, { credentials: "same-origin" });
      if (r.redirected || !r.ok) { location.reload(); return; }
      box.innerHTML = await r.text();
      wireOrphans(box);
      $$("form", box).forEach((f) => f.addEventListener("submit", () => {
        const b = f.querySelector("button[type=submit]");
        if (b) { b.setAttribute("aria-busy", "true"); setTimeout(() => { b.disabled = true; }, 0); }
      }));
    } catch (e) {
      box.innerHTML = `<p class="hint">${t("load_error", "Could not load this part: reload the page.")}</p>`;
    } finally {
      box.removeAttribute("aria-busy");
    }
  };
  $$("[data-load]").forEach((box) => { if (!box.querySelector(".health-item:not(.loading)")) load(box, box.dataset.load); });
  $$("[data-reload]").forEach((btn) => btn.addEventListener("click", (e) => {
    const box = $(btn.dataset.reload);
    if (!box) return;
    e.preventDefault();
    const url = new URL(box.dataset.load, location.href);
    url.searchParams.set("fresh", "1");
    load(box, url.pathname + url.search);
  }));

  /* --- A link to "#app-jellyfin" opens that item (Status page -> Apps or Services page) -------------------------------- */
  const openTarget = () => {
    if (!location.hash) return;
    const el = document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (!el || !el.classList.contains("target")) return;
    if (el.tagName === "DETAILS") el.open = true;
    $$(".target.highlight").forEach((other) => other.classList.remove("highlight"));
    el.classList.add("highlight");
    el.scrollIntoView({ block: "start" });
    const first = el.querySelector("input:not([type=hidden]):not([disabled]), select");
    if (first) first.focus({ preventScroll: true });
  };
  openTarget();
  window.addEventListener("hashchange", openTarget);

  /* --- Dates and times in the browser's time zone: the server's is often UTC ------------------------------------ */
  $$("time[data-time]").forEach((el) => {
    el.textContent = new Date(el.dataset.time * 1000).toLocaleString(document.documentElement.lang, { dateStyle: "full", timeStyle: "short" });
  });

  /* --- Announcements: live preview, formatting buttons, pictures, recipients -------------------------------------------- */
  const DRAFT = "homeroster-announcement";
  const composer = $("#announcement");
  if (composer) {
    const { kind, subject, body, extra, csrf } = composer.elements;  // no extra when editing a template
    const saved = composer.hasAttribute("data-saved");
    let unsaved = saved && composer.hasAttribute("data-unsaved");
    const frame = $("#preview"), send = (url, fields) => {
      const data = new FormData();
      Object.entries({ csrf: csrf.value, ...fields }).forEach(([k, v]) => data.append(k, v));
      return fetch(url, { method: "POST", body: data, credentials: "same-origin" });
    };
    const message = () => ({ kind: kind.value, subject: subject.value, body: body.value });

    // The frame stays loaded (its page allows the inline styles of e-mails): replacing its content neither blinks nor scrolls.
    let last = 0, timer = null;
    const preview = async () => {
      const n = ++last;
      let html = null;
      try {
        const r = await send("/announcements/preview", message());
        if (r.ok && !r.redirected) html = await r.text();
      } catch (_) { /* offline */ }
      if (n !== last) return;  // an older answer arriving late
      $("#preview-error").hidden = html !== null;
      if (html !== null) frame.contentDocument.documentElement.innerHTML = html;
    };
    const changed = () => {
      unsaved = saved;
      if (!saved) {
        try { localStorage.setItem(DRAFT, JSON.stringify({ ...message(), extra: extra.value })); } catch (_) { /* storage blocked */ }
      }
      clearTimeout(timer);
      timer = setTimeout(preview, 250);
    };

    // An unfinished message (closed tab, expired session) comes back.
    if (composer.hasAttribute("data-fresh")) {
      try {
        const draft = JSON.parse(localStorage.getItem(DRAFT));
        if (draft && (draft.subject || draft.body)) ["kind", "subject", "body", "extra"].forEach((k) => { composer.elements[k].value = draft[k]; });
      } catch (_) { /* none, or storage blocked */ }
    }
    // A draft or a template is kept on the server: the browser asks before losing the changes.
    window.addEventListener("beforeunload", (e) => { if (unsaved) e.preventDefault(); });
    composer.addEventListener("submit", (e) => { if (!e.defaultPrevented) unsaved = false; });
    composer.addEventListener("change", () => { unsaved = saved; });
    [subject, body, extra].filter(Boolean).forEach((field) => field.addEventListener("input", changed));
    const starters = Array.from(kind.options, (o) => o.dataset.starter.trim());
    kind.addEventListener("change", () => {
      const starter = kind.selectedOptions[0].dataset.starter;
      if (!body.value.trim() || starters.includes(body.value.trim())) body.value = starter;  // never over the admin's own text
      changed();
    });
    // Links must not open inside the frame.
    const ready = () => { frame.contentDocument.addEventListener("click", (e) => { if (e.target.closest("a")) e.preventDefault(); }); preview(); };
    if (frame.contentDocument && frame.contentDocument.readyState === "complete" && frame.contentDocument.URL !== "about:blank") ready();
    frame.addEventListener("load", ready);

    // insertText keeps Ctrl+Z working, unlike changing the value.
    const insert = (text, selectFrom, selectTo) => {
      body.focus();
      const at = body.selectionStart;
      if (!document.execCommand("insertText", false, text)) { body.setRangeText(text, at, body.selectionEnd, "end"); changed(); }
      if (selectFrom !== undefined) body.setSelectionRange(at + selectFrom, at + selectTo);
    };
    const lineBreaks = () => {
      const before = body.value.slice(0, body.selectionStart);
      return !before || before.endsWith("\n\n") ? "" : before.endsWith("\n") ? "\n" : "\n\n";
    };
    $$("[data-insert]", composer).forEach((btn) => btn.addEventListener("click", () => {
      const start = btn.dataset.insert, end = btn.dataset.after || "";
      if (btn.hasAttribute("data-plain")) return insert(start);
      const gap = btn.hasAttribute("data-line") ? lineBreaks() : "";
      const text = body.value.slice(body.selectionStart, body.selectionEnd) || btn.textContent.trim();
      const from = gap.length + start.length, url = end.indexOf("https://");
      if (url < 0) insert(gap + start + text + end, from, from + text.length);
      else insert(gap + start + text + end, from + text.length + url, from + text.length + url + 8);  // the address to type
    }));

    // Pictures: shrunk here to twice the width of the e-mail, then attached to it (the server is not on the internet).
    const shrink = async (file) => {
      const picture = await createImageBitmap(file), scale = Math.min(1, 1120 / picture.width, 2400 / picture.height);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(picture.width * scale)); canvas.height = Math.max(1, Math.round(picture.height * scale));
      const draw = canvas.getContext("2d");
      const blob = (type) => new Promise((done) => canvas.toBlob(done, type, 0.86));
      draw.drawImage(picture, 0, 0, canvas.width, canvas.height);
      if (file.type !== "image/jpeg") {  // PNG keeps transparency and sharp text, unless it is a heavy photo
        const png = await blob("image/png");
        if (png.size < 600000) return png;
      }
      draw.globalCompositeOperation = "destination-over";
      draw.fillStyle = "#ffffff"; draw.fillRect(0, 0, canvas.width, canvas.height);
      return blob("image/jpeg");
    };
    const addImages = async (files) => {
      const error = $("#image-error");
      error.hidden = true;
      for (const file of files) {
        try {
          const r = await send("/announcements/images", { file: await shrink(file) });
          const answer = await r.json();
          if (!answer.id) throw new Error(answer.error);
          const name = file.name.replace(/\.[^.]*$/, "").replace(/[[\]\n]/g, " ").trim();
          insert(`${lineBreaks()}![${name}](image:${answer.id})\n\n`);
        } catch (_) {
          error.textContent = `${file.name} : ${t("image_error", "this picture cannot be used")}`;
          error.hidden = false;
        }
      }
    };
    const pictures = (transfer) => Array.from(transfer ? transfer.files : []).filter((f) => f.type.startsWith("image/"));
    $("#image").addEventListener("change", async (e) => { await addImages(Array.from(e.target.files)); e.target.value = ""; });
    body.addEventListener("paste", (e) => { const f = pictures(e.clipboardData); if (f.length) { e.preventDefault(); addImages(f); } });
    body.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); body.classList.add("dragging"); } });
    body.addEventListener("dragleave", () => body.classList.remove("dragging"));
    body.addEventListener("drop", (e) => {
      body.classList.remove("dragging");
      if (!e.dataTransfer.files.length) return;
      e.preventDefault();
      addImages(pictures(e.dataTransfer));
    });

    const boxes = $$("input[name=people]", composer);
    const count = () => {
      if (!extra) return;
      const n = boxes.filter((b) => b.checked).length + extra.value.split(/[,;]/).filter((a) => a.trim()).length;
      $("#selected").textContent = n;
      composer.dataset.confirm = composer.dataset.confirmMany.replace("{n}", n);
    };
    // One app and one language at a time, combined: "Jellyfin" then "English" keeps the English speakers of Jellyfin.
    let app = "", language = "";
    const pick = (nobody) => {
      boxes.forEach((b) => {
        b.checked = !nobody && !b.disabled && (!app || b.dataset.apps.split(" ").includes(app)) && (!language || b.dataset.language === language);
      });
      $$("[data-pick][aria-pressed]", composer).forEach((b) => b.setAttribute("aria-pressed", b.dataset.pick === app));
      $$("[data-pick-language]", composer).forEach((b) => b.setAttribute("aria-pressed", b.dataset.pickLanguage === language));
      unsaved = saved;
      count();
    };
    $$("[data-pick]", composer).forEach((btn) => btn.addEventListener("click", () => {
      const id = btn.dataset.pick, all = id === "*" || !id;
      if (all) language = "";
      app = all || app === id ? "" : id;
      pick(!id);
    }));
    $$("[data-pick-language]", composer).forEach((btn) => btn.addEventListener("click", () => {
      language = language === btn.dataset.pickLanguage ? "" : btn.dataset.pickLanguage;
      pick(false);
    }));

    const when = $("#when");
    if (when) {
      if (when.dataset.time) {
        const d = new Date(when.dataset.time * 1000);
        when.value = new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
      }
      when.addEventListener("input", () => {
        unsaved = saved;
        composer.elements.send_at.value = when.value ? Math.floor(new Date(when.value).getTime() / 1000) : "";
      });
      // The date is only required by its own button (the form is checked right after the click).
      $("#schedule").addEventListener("click", () => { when.required = true; setTimeout(() => { when.required = false; }); });
      // Enter would press the first button of the form: scheduling or sending must be a choice.
      composer.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) e.preventDefault(); });
    }
    boxes.forEach((b) => b.addEventListener("change", count));
    if (extra) extra.addEventListener("input", count);
    count();

    const test = $("#send-test"), result = $("#test-result");
    const ask = async (btn, url, fields) => {
      btn.disabled = true;
      result.textContent = t("running");
      try { result.textContent = (await (await send(url, fields)).json()).message; }
      catch (_) { result.textContent = t("load_error"); }
      btn.disabled = false;
    };
    test.addEventListener("click", () => ask(test, "/announcements/test", message()));
    const save = $("#save-template");
    if (save) save.addEventListener("click", () => {
      const name = prompt(save.dataset.ask, subject.value);
      if (name !== null) ask(save, "/announcements/templates", { ...message(), name });
    });
  }
  if (["sent", "saved"].some((k) => new URLSearchParams(location.search).get(k) === "1")) {  // no longer only in the browser
    try { localStorage.removeItem(DRAFT); } catch (_) { /* storage blocked */ }
    history.replaceState(null, "", location.pathname);
  }
  $$("[data-poll]").forEach((box) => {
    const poll = async () => {
      if (!$("[data-sending]", box)) return;
      try {
        const r = await fetch(box.dataset.poll, { credentials: "same-origin" });
        if (r.redirected || !r.ok) { location.reload(); return; }
        box.innerHTML = await r.text();
      } catch (_) { /* retry below */ }
      setTimeout(poll, 1000);
    };
    setTimeout(poll, 700);
  });

  /* --- Live creation: follow the steps --------------------------------------------------------------------------------- */
  const job = $("#job");
  if (job) {
    const icons = { ok: "check", error: "x", skip: "x", pending: "", running: "" };
    const render = (steps) => {
      steps.forEach((s) => {
        const row = $(`[data-step="${s.key}"]`, job);
        if (!row) return;
        row.className = "step " + s.status;
        const bullet = $(".bullet", row);
        bullet.innerHTML = s.status === "running" ? '<span class="spinner"></span>'
          : icons[s.status] ? `<svg class="icon"><use href="${ICONS}${icons[s.status]}"></use></svg>` : "";
        $(".msg", row).textContent = s.message || (s.status === "pending" ? t("pending") : s.status === "running" ? t("running") : "");
      });
    };
    const poll = async () => {
      try {
        const r = await fetch(job.dataset.api, { credentials: "same-origin" });
        if (r.ok) {
          const data = await r.json();
          render(data.steps);
          if (data.status !== "running") {
            $("#job-running").classList.add("hidden");
            $(data.status === "done" ? "#job-done" : "#job-partial").classList.remove("hidden");
            const pid = data.result.person_id, device = data.result.device_id;
            $$("[data-person-link]").forEach((a) => { a.href = `/people/${pid}`; });
            if (device) {
              $("#job-qr").classList.remove("hidden");
              const btn = $("#job-qr-open");
              btn.dataset.qr = `/people/${pid}/devices/qr?device=${encodeURIComponent(device)}`;
              btn.dataset.qrConf = `/people/${pid}/devices/conf?device=${encodeURIComponent(device)}`;
              btn.dataset.qrTitle = data.result.device_name || t("qr_title");
              const r2 = await fetch(btn.dataset.qr, { credentials: "same-origin" });
              $("#job-qr-inline").innerHTML = await r2.text();
              $("#job-qr-name").textContent = data.result.device_name || "";
              btn.addEventListener("click", () => openQr(btn.dataset.qr, btn.dataset.qrTitle, btn.dataset.qrConf));
              $("#job-qr-download").href = btn.dataset.qrConf;
            }
            return;
          }
        }
      } catch (e) { /* retry below */ }
      setTimeout(poll, 800);
    };
    poll();
  }
})();
