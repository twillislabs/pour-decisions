{
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const STATIONS = ["A", "B", "C", "D", "E", "F"];
  const BUSY = ["waiting_glass", "pouring", "paused", "remove_glass"];
  const END = ["done", "cancelled"];
  const SWATCHES = ["#ff4f8b", "#ffd23f", "#3ddc97", "#3ec1ff", "#ff8c42", "#b98cff", "#ff6b6b", "#7ee8fa", "#c6e377", "#f9a8d4"];
  const GLASS_ML = 250;

  let state = null;
  let view = "drinks";
  let scale = 1;
  let openDrink = null;
  let editingId = null;
  let editColor = SWATCHES[0];
  let overlayOpen = false;
  let lastJobKey = "";
  const mix = {}, multi = {}, pumpMl = {};

  // ---------- appearance: dark by default, per screen ----------
  const themePref = () => localStorage.getItem("pd.theme") || "dark";
  const isDark = () => document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  function setTheme(t) {
    localStorage.setItem("pd.theme", t);
    if (t === "system") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
    paintTheme();
  }
  function paintTheme() {
    const dark = isDark();
    $("#metaTheme").setAttribute("content", dark ? "#1d0f2e" : "#ffd23f");
    $("#btnTheme").classList.toggle("is-dark", dark);
    $("#btnTheme").setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
    $$("#themeSeg [data-themepick]").forEach((b) => b.classList.toggle("on", b.dataset.themepick === themePref()));
  }
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", paintTheme);

  // ---------- units: everything is stored and sent in ml; oz is display only ----------
  const OZ = 29.5735;
  // Each screen follows the bar's default (Maintenance → This bar) until someone taps the ml/oz switch on it.
  { const q = new URLSearchParams(location.search).get("unit"); if (q === "oz" || q === "ml") localStorage.setItem("pd.unit", q); }
  localStorage.removeItem("barsys.unit");
  let unit = localStorage.getItem("pd.unit") || "oz";
  const trim = (s) => s.replace(/\.?0+$/, "");
  function fmt(ml) {
    if (unit === "ml") return `${Math.round(ml)} ml`;
    const n = Math.round((ml / OZ) * 20) / 20;   // nearest 0.05 oz hides ml rounding (30 ml shows as 1 oz)
    return `${trim(n.toFixed(2))} oz`;
  }
  const toDisp = (ml) => (unit === "oz" ? Math.round((ml / OZ) * 20) / 20 : Math.round(ml));
  const toMl = (v) => Math.round(unit === "oz" ? v * OZ : v);
  function setUnit(u, remember = true) {
    unit = u;
    if (remember) localStorage.setItem("pd.unit", u);
    $$("#btnUnit [data-u]").forEach((el) => el.classList.toggle("on", el.dataset.u === u));
    if (state) renderAll();
  }

  // ---------- ingredient colours ----------
  const ING_COLORS = [
    [/blue cura|curacao/, "#2e9bff"], [/lime/, "#8be04e"], [/lemon/, "#ffe14d"], [/orange|triple|cointreau|aperol/, "#ff9f1c"],
    [/cranberr|grenadine|cherry|campari|raspberr|strawberr/, "#e8285f"], [/pineapple|passion|mango/, "#ffd23f"],
    [/cola|coffee|kahl|espresso/, "#6b3a1f"], [/whisk|bourbon|brandy|cognac|dark rum|spiced|amaretto/, "#d0802c"],
    [/syrup|honey|agave/, "#f3c969"], [/peach|apricot/, "#ffb38a"], [/mint|melon|midori/, "#3ddc97"],
    [/cream|coconut|milk|baileys/, "#fff1dc"], [/tonic|soda|water|sprite|lemonade|ginger/, "#d4f1ff"],
    [/vodka|gin|tequila|rum|sake|vermouth|prosecco|wine/, "#e4f3ff"],
  ];
  function ingColor(name) {
    const n = (name || "").toLowerCase();
    for (const [re, c] of ING_COLORS) if (re.test(n)) return c;
    let h = 0; for (const ch of n) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return SWATCHES[h % SWATCHES.length];
  }
  const norm = (s) => (s || "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
  const stationOf = (ing) => STATIONS.find((s) => norm(state.stations[s]?.ingredient) === norm(ing));

  // ---------- ingredient autocomplete ----------
  const CATALOG = ["Vodka", "Gin", "White Rum", "Dark Rum", "Spiced Rum", "Coconut Rum", "Tequila", "Mezcal", "Whiskey", "Bourbon", "Rye Whiskey", "Scotch",
    "Brandy", "Cognac", "Triple Sec", "Cointreau", "Grand Marnier", "Blue Curacao", "Amaretto", "Kahlua", "Coffee Liqueur", "Baileys", "Peach Schnapps",
    "Midori", "Malibu", "Chambord", "St-Germain", "Campari", "Aperol", "Sweet Vermouth", "Dry Vermouth", "Lillet Blanc", "Prosecco", "Sake",
    "Lime Juice", "Lemon Juice", "Orange Juice", "Grapefruit Juice", "Pineapple Juice", "Cranberry Juice", "Apple Juice", "Tomato Juice", "Passion Fruit Juice",
    "Mango Juice", "Pomegranate Juice", "Simple Syrup", "Honey Syrup", "Agave Syrup", "Grenadine", "Orgeat", "Raspberry Syrup", "Ginger Syrup",
    "Cola", "Tonic Water", "Soda Water", "Ginger Beer", "Ginger Ale", "Lemonade", "Lemon-Lime Soda", "Cream of Coconut", "Coconut Milk", "Cream",
    "Cold Brew Coffee", "Espresso", "Water"];
  function acCandidates() {
    const names = new Map(); // lower -> {name, drinks:Set, bottle}
    const add = (n) => { const k = norm(n); if (k && !names.has(k)) names.set(k, { name: n.trim(), drinks: new Set(), bottle: null }); return names.get(k); };
    state.drinks.forEach((d) => d.ingredients.forEach((i) => add(i.ingredient).drinks.add(d.name)));
    STATIONS.forEach((s) => { const n = state.stations[s]?.ingredient; if (n) add(n).bottle = s; });
    CATALOG.forEach(add);
    return [...names.values()];
  }
  function acScore(c, q) {
    const n = c.name.toLowerCase();
    if (!q) return c.drinks.size ? 50 + c.drinks.size : 0;
    if (n === q) return 100;
    if (n.startsWith(q)) return 80 + c.drinks.size;
    if (n.split(/[\s-]+/).some((w) => w.startsWith(q))) return 60 + c.drinks.size;
    if (n.includes(q)) return 40 + c.drinks.size;
    // forgiving: every typed letter appears in order (e.g. "lmjc" -> Lime Juice)
    let i = 0; for (const ch of n) if (ch === q[i]) i++;
    return i === q.length && q.length > 2 ? 20 : 0;
  }
  function acHint(c, forBottle) {
    if (forBottle) {
      const missingFor = state.drinks.filter((d) => d.missing.some((m) => norm(m) === norm(c.name))).length;
      if (c.bottle) return `Already in station ${c.bottle}`;
      if (missingFor) return `Unlocks ${missingFor} drink${missingFor > 1 ? "s" : ""}`;
    } else if (c.bottle) return `In station ${c.bottle}`;
    if (c.drinks.size) return `In ${c.drinks.size} recipe${c.drinks.size > 1 ? "s" : ""}`;
    return "";
  }
  let ac = null; // {input, box, items, idx}
  function acClose() { if (ac) { ac.box.remove(); ac.input.setAttribute("aria-expanded", "false"); ac = null; } }
  // The list lives in the top layer (a popover), so a popup's scroll area can't clip it, and sits
  // under the input, or above it when there isn't room below.
  function acPlace() {
    if (!ac) return;
    const r = ac.input.getBoundingClientRect(), b = ac.box.style, gap = 6;
    if (r.bottom < 0 || r.top > innerHeight) return acClose();
    const below = innerHeight - r.bottom - gap - 8, above = r.top - gap - 8, up = below < 220 && above > below;
    b.left = Math.max(8, Math.min(r.left, innerWidth - Math.max(r.width, 260) - 8)) + "px";
    b.width = Math.max(r.width, 260) + "px";
    b.maxHeight = Math.min(360, up ? above : below) + "px";
    b.top = up ? "auto" : r.bottom + gap + "px";
    b.bottom = up ? innerHeight - r.top + gap + "px" : "auto";
  }
  addEventListener("resize", acPlace);
  document.addEventListener("scroll", acPlace, true);
  function acOpen(input) {
    const q = norm(input.value), forBottle = !!input.dataset.bottle;
    let items = acCandidates().map((c) => ({ c, s: acScore(c, q) })).filter((x) => x.s > 0 || !q);
    if (forBottle && !q) items.forEach((x) => (x.s = state.drinks.filter((d) => d.missing.some((m) => norm(m) === norm(x.c.name))).length * 10 + (x.c.drinks.size ? 1 : 0)));
    items = items.sort((a, b) => b.s - a.s || a.c.name.localeCompare(b.c.name)).slice(0, 7).map((x) => x.c);
    if (q && items.length === 1 && norm(items[0].name) === q) items = [];
    if (!items.length) return acClose();
    if (!ac || ac.input !== input) {
      acClose();
      const box = document.createElement("div");
      box.className = "ac"; box.setAttribute("role", "listbox"); box.id = "ac-list";
      input.parentElement.classList.add("ac-host");
      box.popover = "manual"; (input.closest("dialog") || document.body).append(box); box.showPopover?.();
      input.setAttribute("aria-controls", "ac-list"); input.setAttribute("aria-autocomplete", "list");
      ac = { input, box, items: [], idx: -1 };
    }
    ac.items = items; ac.idx = -1; input.setAttribute("aria-expanded", "true");
    const qq = input.value.trim();
    ac.box.innerHTML = items.map((c, i) => {
      const hint = acHint(c, forBottle), n = esc(c.name);
      const at = qq ? c.name.toLowerCase().indexOf(qq.toLowerCase()) : -1;
      const label = at >= 0 ? esc(c.name.slice(0, at)) + "<b>" + esc(c.name.slice(at, at + qq.length)) + "</b>" + esc(c.name.slice(at + qq.length)) : n;
      return `<div class="ac-opt" role="option" id="ac-${i}" data-i="${i}"><span class="sw" style="--lc:${ingColor(c.name)}"></span><span class="ac-name">${label}</span>${hint ? `<span class="ac-hint">${esc(hint)}</span>` : ""}</div>`;
    }).join("");
    acPlace();
  }
  function acPick(i) {
    if (!ac || !ac.items[i]) return;
    const input = ac.input; input.value = ac.items[i].name;
    acClose();
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    if (input.dataset.bottle) input.blur();
  }
  function acMove(d) {
    if (!ac) return;
    ac.idx = (ac.idx + d + ac.items.length) % ac.items.length;
    $$(".ac-opt", ac.box).forEach((el, i) => el.classList.toggle("on", i === ac.idx));
    ac.input.setAttribute("aria-activedescendant", "ac-" + ac.idx);
  }
  const isAc = (el) => el?.matches?.("input[data-ac]");
  document.addEventListener("focusin", (e) => { if (isAc(e.target)) acOpen(e.target); });
  document.addEventListener("input", (e) => { if (isAc(e.target) && e.isTrusted) acOpen(e.target); });
  document.addEventListener("focusout", (e) => { if (ac && e.target === ac.input) setTimeout(() => { if (ac && document.activeElement !== ac.input) acClose(); }, 120); });
  document.addEventListener("keydown", (e) => {
    if (!ac || e.target !== ac.input) return;
    if (e.key === "ArrowDown") { e.preventDefault(); acMove(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); acMove(-1); }
    else if (e.key === "Enter" && ac.idx >= 0) { e.preventDefault(); acPick(ac.idx); }
    else if (e.key === "Escape") acClose();
  });
  // pointerdown (not click) so the pick lands before the input loses focus
  document.addEventListener("pointerdown", (e) => {
    const o = e.target.closest?.(".ac-opt"); if (!o) return;
    e.preventDefault(); acPick(+o.dataset.i);
  });

  // ---------- themed confirm / prompt ----------
  const ASK_ICONS = {
    q: `<svg viewBox="0 0 48 48"><circle cx="24" cy="24" r="21" fill="#ffd23f" stroke="#2a1240" stroke-width="3"/><path d="M18 19a6 6 0 1 1 8.5 5.4c-1.6.8-2.5 2-2.5 3.6v1" fill="none" stroke="#2a1240" stroke-width="3.5" stroke-linecap="round"/><circle cx="24" cy="35" r="2.3" fill="#2a1240"/></svg>`,
    warn: `<svg viewBox="0 0 48 48"><path d="M24 4l21 38H3z" fill="#ff6b6b" stroke="#2a1240" stroke-width="3" stroke-linejoin="round"/><path d="M24 18v11" stroke="#fff" stroke-width="4" stroke-linecap="round"/><circle cx="24" cy="35" r="2.4" fill="#fff"/></svg>`,
    name: `<svg viewBox="0 0 48 48"><circle cx="24" cy="24" r="21" fill="#3ec1ff" stroke="#2a1240" stroke-width="3"/><circle cx="24" cy="19" r="6.5" fill="#fff" stroke="#2a1240" stroke-width="3"/><path d="M12 37c2-7 7-9 12-9s10 2 12 9" fill="#fff" stroke="#2a1240" stroke-width="3" stroke-linejoin="round"/></svg>`,
  };
  function ask({ title, text = "", ok = "OK", cancel = "Cancel", danger = false, input = null, icon }) {
    const dlg = $("#askDlg"), inp = $("#askInput");
    $("#askTitle").textContent = title;
    $("#askText").textContent = text;
    $("#askText").classList.toggle("hidden", !text);
    $("#askIcon").innerHTML = ASK_ICONS[icon || (input !== null ? "name" : danger ? "warn" : "q")];
    $("#askOk").textContent = ok;
    $("#askOk").className = "btn " + (danger ? "stop" : "go");
    $("#askCancel").textContent = cancel;
    inp.classList.toggle("hidden", input === null);
    inp.value = input?.value || ""; inp.placeholder = input?.placeholder || "";
    dlg.returnValue = "";
    dlg.showModal();
    if (input !== null) setTimeout(() => inp.focus(), 50);
    return new Promise((resolve) => {
      $("#askCancel").onclick = () => dlg.close("cancel");
      dlg.addEventListener("close", () => {
        const yes = dlg.returnValue === "ok";
        resolve(input !== null ? (yes ? inp.value.trim() : null) : yes);
      }, { once: true });
    });
  }

  // ---------- by-hand items (ice, toppers, garnishes) ----------
  const TOOLS = /^(shaker tin|mixing glass)$/i;   // older recipes; the mixer cup replaces these
  const handOf = (d, when) => (d?.hand || []).filter((h) => !when || h.when === when);
  function handIcon(item) {
    if (/^pour$/i.test(item)) return `<svg class="hi" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h9l-1 9H5z" fill="#ff4f8b" stroke="#2a1240" stroke-width="2" stroke-linejoin="round" transform="rotate(-25 8 10)"/><path d="M15 13v6M12 19h6" stroke="#2a1240" stroke-width="2" stroke-linecap="round"/></svg>`;
    if (/^ice$/i.test(item)) return `<svg class="hi" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 8l7-4 7 4v8l-7 4-7-4z" fill="#d4f1ff" stroke="#2a1240" stroke-width="2" stroke-linejoin="round"/><path d="M5 8l7 4 7-4M12 12v8" fill="none" stroke="#2a1240" stroke-width="1.6"/></svg>`;
    if (TOOLS.test(item)) return `<svg class="hi" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3h10l-1.5 18h-7z" fill="#e8e3ee" stroke="#2a1240" stroke-width="2" stroke-linejoin="round"/></svg>`;
    return `<span class="sw" style="--lc:${ingColor(item)}"></span>`;
  }
  const handLi = (h) => `<li>${handIcon(h.item)}<b>${esc(h.item)}</b>${h.note ? `<span>${esc(h.note)}</span>` : ""}</li>`;
  function handSummary(d) { // short list for cards: "+ Ice, Lime wedge"
    const xs = handOf(d).filter((h) => !TOOLS.test(h.item)).map((h) => h.item);
    return [...new Set(xs)].join(", ");
  }

  // ---------- drawings ----------
  function glassHTML(layers, opts = {}) {
    return `<div class="glass-wrap ${opts.cls || ""}"><div class="glass-liquid">${layers.map((l, i) =>
      `<div class="layer" data-i="${i}" style="--lc:${l.color};height:${l.h ?? 0}%"></div>`).join("")}</div>
      <svg class="glass-line" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path d="M9 6 L91 6 L80 97 L20 97 Z"/><path class="shine" d="M21 16 L27 86"/></svg>
      ${opts.garnish ? `<div class="garnish" style="--g:${opts.garnish}"></div>` : ""}</div>`;
  }
  function drinkLayers(d, fill = 86) {
    const total = d.ingredients.reduce((a, i) => a + i.ml, 0) || 1;
    return d.ingredients.map((i) => ({ color: ingColor(i.ingredient), h: (i.ml / total) * fill, name: i.ingredient }));
  }
  function garnishFor(d) {
    const n = d.ingredients.map((i) => i.ingredient.toLowerCase()).join(" ");
    if (/lime/.test(n)) return "#8be04e";
    if (/lemon/.test(n)) return "#ffe14d";
    if (/orange/.test(n)) return "#ff9f1c";
    return null;
  }
  let bottleN = 0;
  function bottleSVG(letter, ing) {
    const id = "bc" + (++bottleN), c = ing ? ingColor(ing) : "transparent";
    // a built-in station: a rounded tank with a fill slot on the lid
    const tank = "M10 22a8 8 0 0 1 8-8h24a8 8 0 0 1 8 8v86a8 8 0 0 1-8 8H18a8 8 0 0 1-8-8z";
    return `<svg viewBox="0 0 60 120" aria-hidden="true"><defs><clipPath id="${id}"><path d="${tank}"/></clipPath></defs>
      <path d="${tank}" fill="rgba(255,255,255,.55)"/>
      <rect x="0" y="${ing ? 34 : 112}" width="60" height="90" fill="${c}" clip-path="url(#${id})"/>
      <rect x="16" y="62" width="28" height="26" rx="5" fill="#fff" stroke="#2a1240" stroke-width="2.5"/>
      <text x="30" y="81" text-anchor="middle" font-family="Fredoka,system-ui,sans-serif" font-weight="700" font-size="17" fill="#2a1240">${letter}</text>
      <path d="${tank}" fill="none" stroke="#2a1240" stroke-width="3" stroke-linejoin="round"/>
      <rect x="6" y="6" width="48" height="11" rx="4" fill="#2a1240"/><rect x="24" y="9" width="12" height="5" rx="2" fill="#fff" opacity=".85"/></svg>`;
  }

  // ---------- number stepper (themed, hold to repeat) ----------
  function stepperHTML(v, min, max, step, label, attrs = "") {
    // v/min/max are ml; the box works in the display unit
    const oz = unit === "oz";
    const dMin = oz ? 0.25 : min, dMax = oz ? Math.floor((max / OZ) * 4) / 4 : max, by = oz ? 0.25 : step;
    return `<div class="stepper" data-min="${dMin}" data-max="${dMax}" data-stepby="${by}">
      <button type="button" data-sd="-1" aria-label="Less">−</button>
      <input type="number" inputmode="${oz ? "decimal" : "numeric"}" step="any" min="${dMin}" max="${dMax}" value="${toDisp(v)}" data-ml="${Math.round(v)}" aria-label="${esc(label)}" ${attrs}><span class="unit">${unit}</span>
      <button type="button" data-sd="1" aria-label="More">+</button></div>`;
  }
  function stepOnce(btn) {
    const box = btn.closest(".stepper"), inp = box.querySelector("input");
    const min = +box.dataset.min, max = +box.dataset.max, by = +box.dataset.stepby, dir = +btn.dataset.sd;
    let v = parseFloat(inp.value) || 0;
    // snap to the step grid first so 12 -> 15 / 10, then move
    v = dir > 0 ? Math.floor(v / by) * by + by : Math.ceil(v / by) * by - by;
    inp.value = Math.max(min, Math.min(max, v));
    inp.dispatchEvent(new Event("input", { bubbles: true }));
    syncStepper(box);
  }
  function syncStepper(box) {
    const v = parseFloat(box.querySelector("input").value) || 0;
    box.querySelector('[data-sd="-1"]').disabled = v <= +box.dataset.min;
    box.querySelector('[data-sd="1"]').disabled = v >= +box.dataset.max;
  }
  // keep the real ml on the input whenever its shown value changes (capture: runs before other listeners)
  document.addEventListener("input", (e) => {
    const inp = e.target; if (!inp.closest?.(".stepper")) return;
    const v = parseFloat(inp.value); if (v > 0) inp.dataset.ml = toMl(v);
  }, true);
  let holdT = null;
  const stopHold = () => { clearTimeout(holdT); holdT = null; };
  document.addEventListener("pointerdown", (e) => {
    const b = e.target.closest(".stepper button"); if (!b || b.disabled) return;
    e.preventDefault(); stepOnce(b);
    let delay = 380;
    const rep = () => { if (b.disabled) return stopHold(); stepOnce(b); delay = Math.max(70, delay * 0.8); holdT = setTimeout(rep, delay); };
    holdT = setTimeout(rep, delay);
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach((ev) => document.addEventListener(ev, stopHold));
  document.addEventListener("change", (e) => {
    const box = e.target.closest?.(".stepper"); if (!box) return;
    const inp = box.querySelector("input");
    const r = (x) => (unit === "oz" ? Math.round(x * 100) / 100 : Math.round(x));
    inp.value = Math.max(+box.dataset.min, Math.min(+box.dataset.max, r(parseFloat(inp.value) || +box.dataset.min)));
    inp.dispatchEvent(new Event("input", { bubbles: true }));
    syncStepper(box);
  });

  // ---------- api ----------
  async function api(method, url, body) {
    const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, credentials: "same-origin", body: body ? JSON.stringify(body) : undefined });
    const j = await r.json().catch(() => ({}));
    if (r.status === 401 && state?.admin && !url.startsWith("/api/admin/login")) { toast("Admin session ended. Sign in again.", true); reconnect(); }
    if (!r.ok) throw Object.assign(new Error(typeof j.detail === "string" ? j.detail : (j.detail?.[0]?.msg || "Something went wrong")), { status: r.status });
    return j;
  }
  function toast(msg, err) {
    const t = $("#toast"); t.textContent = msg; t.className = "toast show" + (err ? " err" : "");
    clearTimeout(t._h); t._h = setTimeout(() => (t.className = "toast"), 3200);
  }
  async function act(fn, ok) { try { const r = await fn(); if (ok) toast(ok); return r; } catch (e) { toast(e.message, true); } }
  // A pour that may hit "used cup on the tray" (428): ask the person to swap it, then send again.
  async function pourWithCup(send) {
    try { return await send(false); } catch (e) {
      if (e.status !== 428) throw e;
      if (!(await ask({ title: "Swap the cup first", text: e.message.replace(/ Swap it.*$/, "") + " The machine pours as soon as it senses a cup, full or not, so take that one off and put an empty one down.", ok: "An empty cup is on the tray" }))) return null;
      return send(true);
    }
  }

  // ---------- websocket ----------
  let sock = null;
  function connect() {
    sock = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    const me = sock; let ping;
    me.onopen = () => { ping = setInterval(() => me.readyState === 1 && me.send("ping"), 25000); };
    me.onmessage = (m) => {
      const e = JSON.parse(m.data);
      if (e.type === "state") {
        state = e; state.log = state.log || [];
        if (!localStorage.getItem("pd.unit") && state.settings?.unit && state.settings.unit !== unit) setUnit(state.settings.unit, false);
        renderAll();
        if (state.admin && view === "library") refreshLibrary();
        if (!suShown && needsSetup()) { suShown = true; openSetup(state.admin ? 1 : 0); } else renderSetup();
      }
      else if (!state) return;
      else if (e.type === "status") { state.machine = e; renderLive(); if (SU[su] === "machine") renderSetup(); }
      else if (e.type === "log") { state.log.push(e); if (state.log.length > 200) state.log.shift(); renderLog(); }
    };
    me.onclose = () => { clearInterval(ping); if (sock === me) { setConn(false, "Server offline"); setTimeout(connect, 2000); } };
  }
  function reconnect() { const old = sock; sock = null; old && old.close(); connect(); }

  // ---------- render: shared ----------
  function setConn(on, text) { $("#conn").className = "conn " + (on ? "on" : "off"); $("#connText").textContent = text; }
  const m = () => state.machine;
  const canPour = () => m().connected && !BUSY.includes(m().phase);

  function renderAll() {
    document.body.classList.toggle("is-admin", !!state.admin);
    $("#btnAdmin").classList.toggle("on", !!state.admin);
    $("#btnAdminText").textContent = "Settings";
    $("#btnAdmin").setAttribute("aria-label", state.admin ? "Settings (signed in as admin)" : "Settings: set up the bar (needs the admin PIN)");
    if (!state.admin && ["bottles", "maint", "log"].includes(view)) show("drinks");
    renderShelf(); renderWho(); renderDrinks(); renderLive(); renderLog(); renderParty(); renderQr();
    const th = state.theme;
    $("#themePill").classList.toggle("hidden", !th);
    if (th) { $("#themePill").textContent = `Tonight: ${th.name}`; $("#themePill").style.setProperty("--c", th.color); }
    if ($("#libDlg").open) loadLibrary();
    if (!$("#view-mix").contains(document.activeElement)) renderMix();
    if (state.admin) {
      if (!$("#view-bottles").contains(document.activeElement)) renderBottles();
      if (!$("#view-maint").contains(document.activeElement)) renderMaint();
    }
  }
  // ---------- machine connection (Maintenance) ----------
  let scanning = false, scanResults = null;
  const SRC = {
    chosen: "Chosen here, remembered",
    remembered: "Found automatically, remembered",
    configured: "Set in the server settings (BARSYS_ADDRESS)",
    auto: "Searching for any Barsys nearby",
  };
  function bars(rssi) {
    const n = rssi == null ? 4 : rssi > -60 ? 4 : rssi > -70 ? 3 : rssi > -80 ? 2 : 1;
    return `<span class="bars" title="${rssi == null ? "Connected" : rssi + " dBm"}" aria-label="Signal ${n} of 4">${[1, 2, 3, 4].map((i) => `<i class="${i <= n ? "on" : ""}" style="height:${i * 25}%"></i>`).join("")}</span>`;
  }
  function renderMachine() {
    if (!state?.admin) return;
    const mm = m();
    const title = mm.connected ? `Connected to ${esc(mm.name || "Barsys")}` : esc(mm.status_text || "Not connected");
    const canForget = mm.source === "chosen" || mm.source === "remembered";
    $("#machineBox").innerHTML = `<div class="mb-dot ${mm.connected ? "on" : ""}"></div>
      <div class="mb-text"><b>${title}</b>
        <span>${mm.address ? `<code>${esc(mm.address)}</code> · ` : ""}${SRC[mm.source] || ""}</span>
        ${!mm.connected ? `<span class="mb-hint">Keeps trying every few seconds. Check the Barsys is on, close by, and not connected to a phone.</span>` : ""}</div>
      <div class="mb-actions">
        <button type="button" class="btn go small" data-mscan="1" ${scanning ? "disabled" : ""}>${scanning ? "Searching…" : "Search for machines"}</button>
        ${canForget ? `<button type="button" class="btn quiet small" data-mforget="1">Forget this machine</button>` : ""}
      </div>`;
    const list = $("#scanList");
    list.classList.toggle("hidden", !scanning && !scanResults);
    if (scanning) { list.innerHTML = `<p class="sub scan-wait"><span class="spin"></span> Listening for Barsys machines…</p>`; return; }
    if (!scanResults) return;
    list.innerHTML = scanResults.length ? scanResults.map((x) => `<div class="scan-row">${bars(x.rssi)}
        <div class="grow"><b>${esc(x.name)}</b><span><code>${esc(x.address)}</code>${x.rssi != null ? ` · ${x.rssi} dBm` : ""}</span></div>
        ${x.connected || (x.address === mm.address && mm.connected) ? `<span class="pill-ok">In use</span>`
          : `<button type="button" class="btn quiet small" data-muse="${esc(x.address)}" data-mname="${esc(x.name)}">Use this one</button>`}</div>`).join("")
      : `<p class="sub">No Barsys found. Make sure it's switched on and nearby, and that the Barsys phone app isn't connected to it, then search again.</p>`;
  }
  async function scanMachines() {
    scanning = true; scanResults = null; renderMachine();
    try { scanResults = (await api("POST", "/api/machine/scan")).machines; }
    catch (e) { scanResults = null; toast(e.message || "Search failed", true); }
    scanning = false; renderMachine();
  }

  function renderLive() {
    const mm = m();
    renderMachine();
    setConn(mm.connected, mm.connected ? "Connected" : "Offline");
    $("#offlineNote").classList.toggle("hidden", mm.connected);
    renderPour(); renderPumpStates(); renderDrinkButtons(); updateMixTotal(); updateMultiTotal();
  }

  // ---------- drinks ----------
  function renderShelf() {
    // no station drawings for guests: just how many drinks are ready, and a nudge if a station is due a clean
    const ready = state.drinks.filter((d) => !d.missing.length).length;
    $("#readyNote").innerHTML = ready ? `<b>${ready}</b> drink${ready > 1 ? "s" : ""} ready to pour` : "Nothing's ready yet";
    const stale = STATIONS.filter((s) => state.stations[s]?.stale);
    $("#staleNote").textContent = stale.length ? `Station ${stale.join(", ")} is due a clean. Fresh ingredients go off after a day.` : "";
    $("#staleNote").classList.toggle("hidden", !stale.length);
  }
  function drinkSortKey(d) { return (d.missing.length ? 1 : 0); }
  let page = 0;
  const paged = () => document.body.classList.contains("kiosk");
  function pageSize() {
    const g = $("#drinkGrid"), w = g.clientWidth, h = g.clientHeight;
    if (!w || !h) return { cols: 4, rows: 2 };
    const gap = 12, minW = w < 560 ? 155 : 180, minH = h < 420 ? 150 : 190;
    return { cols: Math.max(1, Math.floor((w + gap) / (minW + gap))), rows: Math.max(1, Math.floor((h + gap) / (minH + gap))) };
  }
  // a friendly note when there's nothing to pour: empty menu, empty stations, or nothing that matches
  function menuNote() {
    const loaded = STATIONS.filter((s) => state.stations[s]?.ingredient).length;
    const ready = state.drinks.filter((d) => !d.missing.length).length;
    const btn = (k, label) => `<button type="button" class="btn ${k === "themes" ? "go" : "quiet"} small" data-note="${k}">${label}</button>`;
    if (!state.drinks.length) return {
      title: "The bar's getting ready",
      text: state.admin ? "There's nothing on the menu yet. Pick a party theme and the bar sets up the stations and menu for you, or add drinks from the library."
        : "There's nothing on the menu yet. Ask whoever runs the bar to load some drinks. Check back soon!",
      actions: state.admin ? btn("themes", "Plan a party") + btn("library", "Browse the drink library") : "" };
    if (!loaded) return {
      title: "Nothing's loaded yet",
      text: state.admin ? "All six stations are empty, so no drinks can be poured. Fill the stations at the machine, then tell the bar what's in each one."
        : "The stations are empty right now, so there's nothing to pour. Ask whoever runs the bar to fill them up.",
      actions: state.admin ? btn("themes", "Plan a party") + btn("stations", "Fill the stations") : "" };
    if (!ready) return {
      title: "None of these can be made right now",
      text: "What's loaded doesn't match any drink on the menu. You can still make something from what's there with Mix your own." + (state.admin ? " Or change the stations to suit the menu." : ""),
      actions: btn("mix", "Mix your own") + (state.admin ? btn("themes", "Plan a party") : "") };
    return null;
  }
  function renderMenuNote() {
    const n = menuNote(), el = $("#menuNote");
    el.classList.toggle("hidden", !n);
    if (!n) return;
    el.innerHTML = `<svg class="note-glass" viewBox="0 0 80 100" aria-hidden="true"><path d="M12 10h56l-9 82H21z" fill="#fff" stroke="#2a1240" stroke-width="4" stroke-linejoin="round"/><path d="M27 22l5 60" stroke="#2a1240" stroke-width="3" stroke-linecap="round" opacity=".35"/><circle cx="62" cy="14" r="9" fill="#8be04e" stroke="#2a1240" stroke-width="4"/></svg>
      <div><h2>${esc(n.title)}</h2><p>${esc(n.text)}</p>${n.actions ? `<div class="note-actions">${n.actions}</div>` : ""}</div>`;
  }
  function renderDrinks() {
    renderMenuNote();
    const ds = [...state.drinks].sort((a, b) => drinkSortKey(a) - drinkSortKey(b));
    let cards = ds.map((d) => {
      const off = d.missing.length > 0;
      const hs = handSummary(d), ings = d.ingredients.map((i) => i.ingredient).join(", ") + (hs ? ` + ${hs}` : "");
      return `<button type="button" class="card ${off ? "off" : ""}" data-drink="${esc(d.id)}" style="--c:${esc(d.color)}">
        <div class="card-top">${glassHTML(drinkLayers(d), { garnish: garnishFor(d) })}</div>
        <div class="card-body"><h3>${esc(d.name)}</h3><div class="card-ings">${esc(ings)}</div>
          <div class="card-foot">${off ? `<span class="need">Needs ${esc(d.missing[0])}${d.missing.length > 1 ? " +" + (d.missing.length - 1) : ""}</span>` : `<span>${fmt(d.total_ml * scale)}</span><span class="card-go">Make it</span>`}</div></div>
      </button>`;
    });
    if (state.admin) cards.push(`<button type="button" class="card add" id="btnNewDrink"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg>New drink</button>`);
    const g = $("#drinkGrid"), pager = $("#pager");
    if (!ds.length && !state.admin) cards = [];
    if (paged()) {
      const { cols, rows } = pageSize(), per = cols * rows, pages = Math.max(1, Math.ceil(cards.length / per));
      page = Math.min(page, pages - 1);
      g.style.gridTemplateColumns = `repeat(${cols},minmax(0,1fr))`;
      g.style.gridTemplateRows = `repeat(${rows},minmax(0,1fr))`;
      cards = cards.slice(page * per, page * per + per);
      pager.innerHTML = pages > 1 ? `<button type="button" data-page="-1" aria-label="Previous page" ${page ? "" : "disabled"}>‹</button>
        <span class="dots">${Array.from({ length: pages }, (_, i) => `<i class="${i === page ? "on" : ""}"></i>`).join("")}</span>
        <button type="button" data-page="1" aria-label="Next page" ${page < pages - 1 ? "" : "disabled"}>›</button>` : "";
      pager.classList.toggle("hidden", pages < 2);
    } else {
      g.style.gridTemplateColumns = g.style.gridTemplateRows = "";
      pager.classList.add("hidden");
    }
    g.innerHTML = cards.join("");
  }
  function turnPage(d) { page = Math.max(0, page + d); renderDrinks(); }
  // swipe the menu left/right in kiosk mode
  let swipeX = null, swiped = false;
  $("#drinkGrid").addEventListener("pointerdown", (e) => { swipeX = e.clientX; swiped = false; });
  $("#drinkGrid").addEventListener("pointerup", (e) => {
    if (swipeX === null || !paged()) return;
    const dx = e.clientX - swipeX; swipeX = null;
    if (Math.abs(dx) > 60) { swiped = true; turnPage(dx < 0 ? 1 : -1); }
  });
  $("#drinkGrid").addEventListener("click", (e) => { if (swiped) { e.stopPropagation(); e.preventDefault(); swiped = false; } }, true);
  let resizeT;
  window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => state && paged() && renderDrinks(), 120); });
  function renderDrinkButtons() {
    if (!openDrink) return;
    const d = state.drinks.find((x) => x.id === openDrink);
    if (d) $("#dMake").disabled = !canPour() || d.missing.length > 0;
  }

  // ---------- who chips ----------
  // Names are one list on the server, shared by every screen. Each screen only remembers which name is
  // picked, and forgets it after every pour so the next person doesn't inherit it.
  ["barsys.names", "barsys.who"].forEach((k) => localStorage.removeItem(k));
  const askWho = () => !!state?.settings?.ask_who;
  const names = () => state?.settings?.guests || [];
  let picked = "";
  const who = () => (askWho() && names().some((n) => n.toLowerCase() === picked.toLowerCase()) ? picked : "");
  async function setWho(n) {
    picked = n || "";
    if (n && !names().some((x) => x.toLowerCase() === n.toLowerCase())) {
      try { state.settings.guests = (await api("POST", "/api/guests", { name: n })).guests; } catch (e) { toast(e.message, true); picked = ""; }
    }
    renderWho();
  }
  function renderWho() {
    $("#whoRow").classList.toggle("hidden", !askWho());
    if (!askWho()) return;
    const cur = who(), list = names();
    const wrap = $("#whoChips");
    wrap.innerHTML = list.map((n) => `<button type="button" class="who-chip ${n === cur ? "on" : ""}" data-who="${esc(n)}">${esc(n)}</button>`).join("") +
      `<button type="button" class="who-chip add" id="whoAdd">+ Name</button>`;
  }

  // ---------- drink detail ----------
  function openDetail(id) {
    const d = state.drinks.find((x) => x.id === id); if (!d) return;
    openDrink = id;
    $("#dGlass").style.setProperty("--c", d.color);
    $("#dGlass").innerHTML = glassHTML(drinkLayers(d), { garnish: garnishFor(d) });
    $("#dName").textContent = d.name;
    $("#dDesc").textContent = d.description || "";
    $("#dDesc").classList.toggle("hidden", !d.description);
    const before = handOf(d, "before"), after = handOf(d, "after");
    $("#dExtra").innerHTML = (before.length ? `<h4>While it mixes</h4><ul class="hand-list">${before.map(handLi).join("")}</ul>` : "")
      + ((after.length || before.length) ? `<h4>To finish</h4><ul class="hand-list">${[{ item: "Pour", note: "Tip the mix from the cup into your glass" }, ...after].map(handLi).join("")}</ul>` : "")
      + (d.extra ? `<p>${esc(d.extra)}</p>` : "");
    $("#dExtra").classList.toggle("hidden", !before.length && !after.length && !d.extra);
    fillDetail(d);
    $("#dMissing").textContent = d.missing.length ? `Not on the bar right now: ${d.missing.join(", ")}` : "";
    $("#dMissing").classList.toggle("hidden", !d.missing.length);
    $("#dEdit").classList.toggle("hidden", !state.admin);
    renderDrinkButtons();
    $("#drinkDlg").showModal();
  }
  function fillDetail(d) {
    const miss = new Set(d.missing.map(norm));
    $("#dIngs").innerHTML = d.ingredients.map((i) => `<li class="${miss.has(norm(i.ingredient)) ? "miss" : ""}"><span class="sw" style="--lc:${ingColor(i.ingredient)}"></span>${esc(i.ingredient)}<span class="amt">${fmt(i.ml * scale)}</span></li>`).join("");
    $$("#dSize button").forEach((b) => { const on = parseFloat(b.dataset.scale) === scale; b.classList.toggle("on", on); b.setAttribute("aria-checked", on); });
    $("#dMake").textContent = `Make it · ${fmt(d.total_ml * scale)}`;
  }

  // ---------- pour overlay ----------
  function jobLayers(job) {
    if (!job) return [];
    if (job.drink_id) {
      const d = state.drinks.find((x) => x.id === job.drink_id);
      if (d) return d.ingredients.map((i) => ({ station: stationOf(i.ingredient), color: ingColor(i.ingredient), ml: i.ml * (job.scale || 1) }));
    }
    if (job.portions) return job.portions.map((p) => ({ station: p.station, color: ingColor(state.stations[p.station]?.ingredient), ml: p.ml }));
    return [{ station: null, color: "#ffffffcc", ml: 1 }];
  }
  // The machine forgets the job when it finishes, so remember whether the last one was maintenance.
  let maintJob = false, maintDismiss = null;
  function renderPour() {
    const mm = m(), job = mm.job, phase = mm.phase;
    if (job) maintJob = job.who === "maintenance";
    const active = BUSY.includes(phase) || (END.includes(phase));
    renderCup(active && !maintJob);
    if (!active || maintJob) {
      overlayOpen = false; $("#pour").classList.add("hidden"); $("#mini").classList.add("hidden"); lastJobKey = "";
      // Pump runs report on the Maintenance page; once finished, clear them so guests never see them.
      if (active && maintJob && END.includes(phase) && !maintDismiss)
        maintDismiss = setTimeout(() => { maintDismiss = null; api("POST", "/api/dismiss").catch(() => {}); }, 2500);
      return;
    }
    const d = job?.drink_id ? state.drinks.find((x) => x.id === job.drink_id) : null;
    const key = job ? JSON.stringify([job.name, job.who, job.drink_id, job.scale]) : lastJobKey;
    const layers = jobLayers(job);
    const pour = $("#pour");
    if (key !== lastJobKey && job) {
      lastJobKey = key;
      pour.style.setProperty("--c", d?.color || "#ff4f8b");
      $("#pourGlass").outerHTML = `<div id="pourGlass">${glassHTML(layers.map((l) => ({ color: l.color, h: 0 })), { cls: "huge", garnish: d ? garnishFor(d) : null })}</div>`;
      pour._layers = layers;
    }
    const L = pour._layers || layers;
    const total = L.reduce((a, l) => a + l.ml, 0) || 1;
    const fullOf = (l) => Math.max(6, Math.min(88, (total / GLASS_ML) * 88)) * (l.ml / total);
    const pumps = mm.pumps || {};
    const anyPump = Object.values(pumps).some((v) => v !== "idle");
    $$("#pourGlass .layer").forEach((el, i) => {
      const l = L[i]; if (!l) return;
      let h = 0, grow = false;
      if (phase === "pouring") {
        const st = l.station ? pumps[l.station] : null;
        if (!anyPump) { h = fullOf(l); grow = true; }
        else if (st === "done") h = fullOf(l);
        else if (st === "active") { h = fullOf(l); grow = true; }
      } else if (phase === "remove_glass" || phase === "done") h = fullOf(l);
      else if (phase === "paused" || phase === "cancelled") h = parseFloat(el.style.height) || 0;
      el.classList.toggle("grow", grow);
      el.style.height = h + "%";
    });
    const name = job?.name || "Your drink", person = job?.who;
    const titles = { waiting_glass: "Place the mixer cup", pouring: "Mixing…", paused: "Paused", remove_glass: "Ready! Lift the mixer cup", done: person ? `Cheers, ${person}!` : "Cheers!", cancelled: "Cancelled" };
    const subs = { waiting_glass: "Set the mixer cup on the tray under the spout. It pours and stirs by itself.", pouring: "Leave the cup where it is until it's done.", paused: mm.status_text, remove_glass: "Pour it into your glass and enjoy.", done: "Enjoy your drink.", cancelled: "Nothing more will pour." };
    $("#pourFor").textContent = person ? `${name} for ${person}` : name;
    $("#pourTitle").textContent = titles[phase] || mm.status_text;
    const jd = job?.drink_id && state.drinks.find((x) => x.id === job.drink_id);
    const before = handOf(jd, "before").filter((h) => !TOOLS.test(h.item)), after = handOf(jd, "after").filter((h) => !TOOLS.test(h.item));
    const finishing = phase === "remove_glass" || phase === "done";
    const showHand = (phase === "waiting_glass" || phase === "pouring") ? before
      : finishing ? [{ item: "Pour", note: before.length ? "Tip the mix from the cup into your glass" : "Tip the mix from the cup into a glass" }, ...after] : [];
    if (before.length && phase === "waiting_glass") subs.waiting_glass = "Set the mixer cup on the tray. While it mixes, get your glass ready:";
    if (before.length && phase === "pouring") subs.pouring = "While it mixes, get your glass ready:";
    if (finishing && jd) subs[phase] = "Now finish it:";
    $("#pourHand").innerHTML = showHand.map(handLi).join("");
    $("#pourHand").classList.toggle("hidden", !showHand.length);
    $("#pourSub").textContent = subs[phase] || "";
    pour.classList.toggle("waiting", phase === "waiting_glass");
    $("#pourStop").classList.toggle("hidden", !BUSY.includes(phase) || phase === "remove_glass");
    $("#pourOk").classList.toggle("hidden", !END.includes(phase));
    $("#pourOk").textContent = phase === "cancelled" ? "OK" : "Cheers!";
    if (phase === "cancelled" && mm.cup_used) $("#pourSub").textContent = "Take the cup off the tray before the next drink.";
    pour.classList.toggle("hidden", !overlayOpen);
    $("#mini").classList.toggle("hidden", overlayOpen);
    $("#miniText").textContent = `${person ? person + "'s " : ""}${name}: ${titles[phase] || mm.status_text}`;
  }

  // ---------- used cup on the tray ----------
  const CUP_TEXT = { drink: "A finished drink is on the tray.", pump: "The cup from the last pump run is on the tray.", stopped: "The cup from a stopped pour is on the tray." };
  function renderCup(busyShown) {
    const c = m().cup_used, show = !!c && !busyShown && !BUSY.includes(m().phase);
    $("#cupBar").classList.toggle("hidden", !show);
    if (show) $("#cupText").textContent = `${CUP_TEXT[c] || "There may be a used cup on the tray."} Swap it for an empty one before the next pour.`;
  }
  $("#cupOk").onclick = () => act(() => api("POST", "/api/cup/ready"), "Thanks! Ready for the next one.");

  // ---------- mix your own ----------
  function rangeStyle(el, v, max, color) { el.style.setProperty("--p", (v / max) * 100 + "%"); el.style.setProperty("--lc", color); }
  function renderMix() {
    const max = Math.min(state.limits.station_ml, 150);
    $("#mixList").innerHTML = STATIONS.map((s) => {
      const ing = state.stations[s]?.ingredient, v = ing ? (mix[s] || 0) : 0, c = ingColor(ing);
      return `<div class="mix-row ${ing ? "" : "empty"}" style="--lc:${c}"><div class="tag">${s}</div>
        <div class="mid"><div class="nm">${esc(ing || "Empty station")}</div>
        <input type="range" min="0" max="${max}" step="5" value="${v}" data-mix="${s}" aria-label="${esc(ing || s)} millilitres" ${ing ? "" : "disabled"}></div>
        <div class="ml">${fmt(v)}</div></div>`;
    }).join("");
    $$("#mixList input[type=range]").forEach((el) => rangeStyle(el, +el.value, max, ingColor(state.stations[el.dataset.mix]?.ingredient)));
    drawMixGlass(); updateMixTotal();
  }
  let lastMixTotal = 0;
  function drawMixGlass() {
    const box = $("#mixGlass");
    if (!box.querySelector(".glass-wrap.live")) {   // build once: one layer per station, then only heights change
      box.innerHTML = glassHTML(STATIONS.map(() => ({ color: "transparent", h: 0 })), { cls: "live" });
      box.querySelector(".glass-liquid").insertAdjacentHTML("beforeend", `<div class="surface"></div>`);
      box.querySelector(".glass-wrap").insertAdjacentHTML("beforeend", `<p class="glass-hint">Slide to start mixing</p>`);
    }
    const total = STATIONS.reduce((a, s) => a + (mix[s] || 0), 0);
    const fill = Math.min(1, total / GLASS_ML) * 88;
    const layers = box.querySelectorAll(".layer");
    let top = null;
    STATIONS.forEach((s, i) => {
      const ml = mix[s] || 0, c = ingColor(state.stations[s]?.ingredient);
      layers[i].style.setProperty("--lc", c);
      layers[i].style.height = (total ? (ml / total) * fill : 0) + "%";
      if (ml > 0) top = c;
    });
    const surf = box.querySelector(".surface");
    surf.style.bottom = fill + "%";
    surf.style.setProperty("--lc", top || "transparent");
    surf.classList.toggle("hidden", !total);
    box.querySelector(".glass-hint").classList.toggle("hidden", total > 0);
    // a little slosh when the amount changes
    const wrap = box.querySelector(".glass-wrap");
    if (total !== lastMixTotal && !wrap.classList.contains("slosh")) {
      wrap.classList.add(total > lastMixTotal ? "slosh" : "slosh");
      wrap.addEventListener("animationend", () => wrap.classList.remove("slosh"), { once: true });
    }
    lastMixTotal = total;
  }
  function updateMixTotal() {
    if (!state) return;
    const t = STATIONS.reduce((a, s) => a + (mix[s] || 0), 0);
    $("#mixTotal").textContent = fmt(t);
    $("#btnMix").disabled = !t || !canPour() || t > state.limits.drink_ml;
    $("#btnMix").textContent = t > state.limits.drink_ml ? `Max ${fmt(state.limits.drink_ml)}` : "Pour my mix";
  }

  // ---------- drink library (admin) ----------
  let lib = null, libFilter = "ready";
  async function loadLibrary() {
    lib = await act(() => api("GET", "/api/library"));
    if (lib) renderLibrary();
  }
  function renderLibrary() {
    const ready = lib.drinks.filter((d) => !d.missing.length).length;
    const mine = lib.drinks.filter((d) => !d.builtin).length;
    const chips = [["ready", `Ready now (${ready})`], ["all", `All (${lib.drinks.length})`], ...(mine ? [["mine", `Your recipes (${mine})`]] : []), ["zero", "No alcohol"], ...lib.themes.map((t) => [t.id, t.name])];
    $("#libFilter").innerHTML = chips.map(([k, l]) => `<button type="button" role="tab" data-libf="${k}" class="${k === libFilter ? "on" : ""}" aria-selected="${k === libFilter}">${esc(l)}</button>`).join("");
    const th = lib.themes.find((t) => t.id === libFilter);
    let list = lib.drinks;
    if (libFilter === "ready") list = list.filter((d) => !d.missing.length);
    else if (libFilter === "zero") list = list.filter((d) => d.zero_proof);
    else if (libFilter === "mine") list = list.filter((d) => !d.builtin);
    else if (th) list = th.drinks.map((id) => lib.drinks.find((d) => d.id === id)).filter(Boolean);
    $("#libList").innerHTML = list.length ? list.map((d) => {
      const act = d.on_menu ? `<span class="tag-on">On the menu</span>`
        : `<button type="button" class="btn go small" data-libadd="${esc(d.id)}">Add</button>`;
      const status = d.missing.length ? `<span class="need">Needs ${esc(d.missing.join(", "))}</span>` : `<span class="ready">Ready to pour</span>`;
      return `<div class="lib-row" style="--c:${esc(d.color)}"><div class="lib-glass">${glassHTML(drinkLayers(d), { garnish: garnishFor(d) })}</div>
        <div class="lib-text"><b>${esc(d.name)}</b>${d.zero_proof ? ` <span class="zero">No alcohol</span>` : ""}
          <span class="lib-ings">${d.ingredients.map((i) => `${esc(i.ingredient)} ${fmt(i.ml)}`).join(" · ")}</span>
          ${handSummary(d) ? `<span class="lib-extra">By hand: ${esc(handSummary(d))}</span>` : ""}${status}</div>
        <div class="lib-act">${act}</div></div>`;
    }).join("") : `<div class="empty-state">Nothing here yet. ${libFilter === "ready" ? "Fill some stations, or pick a party theme." : ""}</div>`;
  }

  // ---------- Library page: manage recipes and themes ----------
  let lpTab = "recipes", lpFilter = "all", lpQuery = "", libTimer = null;
  function refreshLibrary() { clearTimeout(libTimer); libTimer = setTimeout(async () => { try { lib = await api("GET", "/api/library"); renderLibPage(); renderThemes(); } catch {} }, 250); }
  function renderLibPage() {
    if (!lib) return;
    $$("#libTabs [data-ltab]").forEach((b) => { b.classList.toggle("on", b.dataset.ltab === lpTab); b.setAttribute("aria-selected", b.dataset.ltab === lpTab); });
    $("#lpRecipes").classList.toggle("hidden", lpTab !== "recipes");
    $("#lpThemes").classList.toggle("hidden", lpTab !== "themes");
    lpTab === "recipes" ? renderLibRecipes() : renderLibThemes();
  }
  function renderLibRecipes() {
    const all = lib.drinks;
    const count = (f) => all.filter(f).length;
    const F = {
      all: [`All (${all.length})`, () => true],
      menu: [`On the menu (${count((d) => d.on_menu)})`, (d) => d.on_menu],
      mine: [`Yours (${count((d) => !d.builtin)})`, (d) => !d.builtin],
      edited: [`Edited (${count((d) => d.edited)})`, (d) => d.edited],
      ready: [`Can make now (${count((d) => !d.missing.length)})`, (d) => !d.missing.length],
      zero: ["No alcohol", (d) => d.zero_proof],
    };
    if (!F[lpFilter]) lpFilter = "all";
    $("#lpFilter").innerHTML = Object.entries(F).map(([k, [l]]) => `<button type="button" role="tab" data-lpf="${k}" class="${k === lpFilter ? "on" : ""}" aria-selected="${k === lpFilter}">${esc(l)}</button>`).join("");
    const q = lpQuery.trim().toLowerCase();
    const list = all.filter(F[lpFilter][1]).filter((d) => !q || d.name.toLowerCase().includes(q) || d.ingredients.some((i) => i.ingredient.toLowerCase().includes(q)));
    $("#lpList").innerHTML = list.length ? list.map((d) => {
      const badges = [d.builtin ? (d.edited ? `<span class="lb ed">Edited</span>` : `<span class="lb">Built-in</span>`) : `<span class="lb mine">Yours</span>`,
        d.zero_proof ? `<span class="zero">No alcohol</span>` : ""].join("");
      const status = d.missing.length ? `<span class="need">Needs ${esc(d.missing.join(", "))}</span>` : `<span class="ready">Ready to pour</span>`;
      return `<div class="lib-row" style="--c:${esc(d.color)}"><div class="lib-glass">${glassHTML(drinkLayers(d), { garnish: garnishFor(d) })}</div>
        <div class="lib-text"><div class="lb-title"><b>${esc(d.name)}</b>${badges}</div>
          <span class="lib-ings">${d.ingredients.map((i) => `${esc(i.ingredient)} ${fmt(i.ml)}`).join(" · ")}</span>
          ${handSummary(d) ? `<span class="lib-extra">By hand: ${esc(handSummary(d))}</span>` : ""}${status}</div>
        <div class="lib-act">
          ${d.on_menu ? `<button type="button" class="btn quiet small on-menu" data-lpoff="${esc(d.id)}" title="Take it off the menu">On the menu ✓</button>`
            : `<button type="button" class="btn go small" data-lpon="${esc(d.id)}">Add to menu</button>`}
          <button type="button" class="btn quiet small" data-lpedit="${esc(d.id)}">Edit</button>
        </div></div>`;
    }).join("") : `<div class="empty-state">${q ? "Nothing matches that search." : "Nothing here yet."}</div>`;
  }
  function renderLibThemes() {
    const names = Object.fromEntries(lib.drinks.map((d) => [d.id, d.name]));
    $("#ltList").innerHTML = lib.themes.length ? lib.themes.map((t) => `<div class="theme-row" style="--c:${esc(t.color)}">
        <div class="tr-head"><b>${esc(t.name)}</b>${t.builtin ? `<span class="lb">Built-in</span>` : `<span class="lb mine">Yours</span>`}${state.theme?.id === t.id ? `<span class="lb live">Loaded now</span>` : ""}</div>
        <span class="sub">${esc(t.tagline || "")}</span>
        <span class="tr-drinks">${t.drinks.length ? t.drinks.map((i) => esc(names[i] || i)).join(" · ") : "No drinks yet"}</span>
        <div class="tr-act"><button type="button" class="btn go small" data-ltload="${esc(t.id)}" ${t.drinks.length ? "" : "disabled"}>Plan this party</button>
          <button type="button" class="btn quiet small" data-ltedit="${esc(t.id)}">Edit</button></div></div>`).join("")
      : `<div class="empty-state">No themes. Make one, or bring back the built-ins.</div>`;
  }

  // theme editor
  let tEdit = null, tColor = SWATCHES[0], tIds = [], tTimer = null;
  function openTheme(t) {
    tEdit = t ? t.id : null; tColor = t?.color || SWATCHES[Math.floor(Math.random() * SWATCHES.length)]; tIds = [...(t?.drinks || [])];
    $("#tTitle").textContent = t ? "Edit theme" : "New theme";
    $("#tName").value = t?.name || ""; $("#tTag").value = t?.tagline || ""; $("#tSearch").value = "";
    $("#tDelete").classList.toggle("hidden", !t);
    renderThemeEditor(); $("#themeDlg").showModal();
  }
  function renderThemeEditor() {
    const list = SWATCHES.includes(tColor) ? SWATCHES : [tColor, ...SWATCHES];
    $("#tColors").innerHTML = list.map((c) => `<button type="button" data-tcolor="${c}" style="--c:${c}" class="${c === tColor ? "on" : ""}" aria-label="Colour ${c}"></button>`).join("");
    const by = Object.fromEntries(lib.drinks.map((d) => [d.id, d]));
    $("#tChosen").innerHTML = tIds.map((id, n) => `<li style="--c:${esc(by[id]?.color || "#ccc")}"><i></i><b>${esc(by[id]?.name || id)}</b>
      <button type="button" class="mini-btn" data-tup="${n}" ${n ? "" : "disabled"} aria-label="Move up">↑</button>
      <button type="button" class="mini-btn" data-tdrop="${n}" aria-label="Remove">×</button></li>`).join("") || `<li class="t-empty">No drinks yet. Search below to add some.</li>`;
    const q = $("#tSearch").value.trim().toLowerCase();
    const hits = lib.drinks.filter((d) => !tIds.includes(d.id) && (!q || d.name.toLowerCase().includes(q) || d.ingredients.some((i) => i.ingredient.toLowerCase().includes(q)))).slice(0, q ? 30 : 12);
    $("#tResults").innerHTML = hits.map((d) => `<button type="button" data-tadd="${esc(d.id)}" style="--c:${esc(d.color)}"><i></i>${esc(d.name)}<small>${esc(d.ingredients.map((i) => i.ingredient).join(", "))}</small></button>`).join("");
    clearTimeout(tTimer);
    if (!tIds.length) { $("#tCover").textContent = ""; return; }
    tTimer = setTimeout(async () => {
      try {
        const r = await api("POST", "/api/plan", { drink_ids: tIds });
        $("#tCover").innerHTML = `Six stations can make <b>${r.covered} of ${r.total}</b> of these.` + (r.covered < r.total ? " Drinks lower in the list are the first to miss out." : "");
      } catch { $("#tCover").textContent = ""; }
    }, 300);
  }
  $("#tSearch").oninput = () => renderThemeEditor();
  $("#themeForm").onsubmit = (e) => {
    e.preventDefault();
    const body = { name: $("#tName").value.trim(), tagline: $("#tTag").value.trim(), color: tColor, drinks: tIds };
    act(async () => { await api(tEdit ? "PUT" : "POST", tEdit ? `/api/themes/${tEdit}` : "/api/themes", body); $("#themeDlg").close(); refreshLibrary(); }, "Theme saved");
  };
  $("#tDelete").onclick = async () => {
    if (!(await ask({ title: "Delete this theme?", text: "Only the theme goes. Its drinks stay in the library.", ok: "Delete theme", danger: true }))) return;
    act(async () => { await api("DELETE", `/api/themes/${tEdit}`); $("#themeDlg").close(); refreshLibrary(); }, "Theme deleted");
  };
  $("#lpSearch").oninput = (e) => { lpQuery = e.target.value; renderLibRecipes(); };
  $("#lpNew").onclick = () => openEditor(null, "library");
  $("#ltNew").onclick = () => openTheme(null);
  $("#lpRestore").onclick = () => act(async () => { const r = await api("POST", "/api/recipes/restore"); refreshLibrary();
    toast(r.recipes.length || r.themes.length ? `Brought back ${r.recipes.length} recipe${r.recipes.length === 1 ? "" : "s"} and ${r.themes.length} theme${r.themes.length === 1 ? "" : "s"}` : "All the built-ins are already here"); });

  // ---------- what can I make with… ----------
  let sugHave = [], sugRes = null, sugTimer = null;
  function openSuggest(prefillStations) {
    if (prefillStations || !sugHave.length) sugHave = STATIONS.map((s) => state.stations[s]?.ingredient).filter(Boolean);
    $("#sugInput").value = "";
    renderSuggest(); runSuggest();
    $("#sugDlg").showModal();
  }
  function sugAdd(v) {
    v = (v || "").trim();
    if (v && !sugHave.some((h) => h.toLowerCase() === v.toLowerCase())) { sugHave.push(v); runSuggest(); }
    $("#sugInput").value = ""; renderSuggest();
  }
  function runSuggest() {
    clearTimeout(sugTimer);
    if (!sugHave.length) { sugRes = null; renderSuggest(); return; }
    sugTimer = setTimeout(async () => {
      try {
        sugRes = await api("GET", "/api/suggest?" + sugHave.map((h) => "have=" + encodeURIComponent(h)).join("&"));
      } catch (e) { toast(e.message, true); sugRes = null; }
      renderSuggest();
    }, 150);
  }
  function sugRow(x, almost) {
    const act = x.on_menu ? `<span class="tag-on">On the menu</span>` : `<button type="button" class="btn go small" data-sugadd="${esc(x.id)}">Add</button>`;
    return `<div class="lib-row" style="--c:${esc(x.color)}"><div class="lib-glass">${glassHTML(drinkLayers(x), { garnish: garnishFor(x) })}</div>
      <div class="lib-text"><b>${esc(x.name)}</b>
        <span class="lib-ings">${x.ingredients.map((i) => `${esc(i.ingredient)} ${fmt(i.ml)}`).join(" · ")}</span>
        ${almost ? `<span class="need">Also needs ${esc(x.missing.join(", "))}</span>` : handSummary(x) ? `<span class="lib-extra">By hand: ${esc(handSummary(x))}</span>` : ""}</div>
      <div class="lib-act">${act}</div></div>`;
  }
  function renderSuggest() {
    $("#sugChips").innerHTML = sugHave.length ? sugHave.map((h, n) => `<span class="sug-chip">${esc(h)}<button type="button" data-sugdrop="${n}" aria-label="Remove ${esc(h)}">×</button></span>`).join("")
      : `<span class="sub">Nothing yet. Add an ingredient above.</span>`;
    const out = $("#sugOut");
    if (!sugRes || !sugHave.length) { out.innerHTML = ""; return; }
    const r = sugRes, notOn = r.ready.filter((x) => !x.on_menu);
    const tips = [];
    if (r.unused.length && r.ready.length) tips.push(`No recipe here uses ${esc(r.unused.join(", "))}.`);
    if (r.best_additions.length) tips.push(`Add <b>${esc(r.best_additions[0].ingredient)}</b> to unlock ${r.best_additions[0].unlocks} more.`);
    const distinct = new Set(r.ready.flatMap((x) => x.ingredients.map((i) => i.ingredient.toLowerCase()))).size;
    out.innerHTML = `<div class="sug-head"><h3>You can make ${r.ready.length} drink${r.ready.length === 1 ? "" : "s"}</h3>
        <div class="sug-acts">${notOn.length ? `<button type="button" class="btn go small" data-sugall="1">Add all ${notOn.length} to the menu</button>` : ""}
          ${r.ready.length && distinct > 6 ? `<button type="button" class="btn quiet small" data-sugplan="1">Plan six stations for these</button>` : ""}</div></div>
      ${tips.length ? `<p class="sub">${tips.join(" ")}</p>` : ""}
      ${distinct > 6 ? `<p class="sub">These use ${distinct} different ingredients, more than the six stations hold. Plan the stations to make the most of them.</p>` : ""}
      <div class="lib-list">${r.ready.map((x) => sugRow(x, false)).join("") || `<div class="empty-state">Nothing complete yet. Try adding a juice or a liqueur.</div>`}</div>
      ${r.almost.length ? `<h3 class="sug-almost">One ingredient short (${r.almost.length})</h3><div class="lib-list">${r.almost.slice(0, 20).map((x) => sugRow(x, true)).join("")}</div>` : ""}`;
  }
  $("#sugForm").onsubmit = (e) => { e.preventDefault(); sugAdd($("#sugInput").value); };
  $("#sugInput").addEventListener("change", (e) => { if (e.target.value.trim()) sugAdd(e.target.value); });
  $("#sugStations").onclick = () => openSuggest(true);
  $("#sugClear").onclick = () => { sugHave = []; sugRes = null; renderSuggest(); $("#sugInput").focus(); };
  $("#lpSuggest").onclick = () => openSuggest(false);


  // ---------- first-run setup guide ----------
  const SU = ["welcome", "pin", "machine", "stations", "prefs", "done"];
  const SU_LABEL = { welcome: "Welcome", pin: "PIN", machine: "Machine", stations: "Stations", prefs: "Options", done: "Done" };
  let su = 0, suShown = false, suMode = null, suTheme = null, suPlan = null, suScan = null, suScanning = false;
  const needsSetup = () => state && !state.settings?.setup_done && (!state.admin_configured || state.admin);
  function openSetup(step = 0) {
    su = step; suMode = null; suTheme = null; suPlan = null; suScan = null;
    if (!$("#setupDlg").open) $("#setupDlg").showModal();
    renderSetup();
  }
  async function finishSetup() {
    if (state.admin) await act(() => api("PUT", "/api/settings", { setup_done: true }));
    $("#setupDlg").close(); show("drinks");
  }
  function suCanNext() {
    const k = SU[su];
    if (k === "pin") return !!state.admin;
    return true;
  }
  function renderSetup() {
    if (!$("#setupDlg").open || !state) return;
    const k = SU[su], mm = m();
    $("#suSteps").innerHTML = SU.map((x, i) => `<li class="${i < su ? "done" : i === su ? "on" : ""}"><i>${i < su ? "✓" : i + 1}</i><span>${SU_LABEL[x]}</span></li>`).join("");
    $("#suBack").classList.toggle("hidden", su === 0 || k === "done");
    $("#suSkip").classList.toggle("hidden", k === "done" || (k !== "welcome" && !state.admin));
    $("#suNext").textContent = k === "welcome" ? "Let's go" : k === "done" ? "Start pouring" : k === "machine" && !mm.connected ? "Skip for now" : "Next";
    $("#suNext").disabled = !suCanNext();
    const loaded = STATIONS.filter((s) => state.stations[s]?.ingredient);
    let h = "";
    if (k === "welcome") h = `<div class="su-hero"><svg viewBox="0 0 80 80" aria-hidden="true"><path d="M16 14h48l-6 52a6 6 0 0 1-6 5H28a6 6 0 0 1-6-5z" fill="var(--sun)" stroke="var(--ink)" stroke-width="4" stroke-linejoin="round"/><path d="M19 38h42" stroke="var(--ink)" stroke-width="4"/><circle cx="60" cy="14" r="9" fill="var(--lime)" stroke="var(--ink)" stroke-width="4"/></svg></div>
      <h2 id="suTitle">Welcome to Pour Decisions</h2>
      <p class="su-lead">Let's get your bar ready. It takes about five minutes, and you can change everything later.</p>
      <ul class="su-list"><li><b>Choose an admin PIN</b> so only you can change the bar.</li><li><b>Connect your Barsys 360</b> over Bluetooth.</li><li><b>Fill the stations</b>: pick a party theme and the bar works out what goes where.</li><li><b>Pick a few options</b>, then start pouring.</li></ul>`;
    else if (k === "pin") h = `<h2 id="suTitle">Choose an admin PIN</h2>
      <p class="su-lead">Guests can order drinks without it. The PIN unlocks the stations, recipes and maintenance.</p>
      ${state.admin ? `<p class="su-ok">✓ You're signed in as admin.</p>`
        : state.admin_configured ? `<p>A PIN is already set${state.pin_from_env ? " in the server settings" : ""}. Sign in with it to carry on.</p><button type="button" class="btn go" data-su="login">Sign in</button>`
        : `<button type="button" class="btn go" data-su="setpin">Choose a PIN</button><p class="sub">4 to 8 digits. You'll type it twice.</p>`}`;
    else if (k === "machine") h = `<h2 id="suTitle">Connect your Barsys 360</h2>
      <ol class="su-list num"><li>Plug the Barsys in and switch it on.</li><li>Close the Barsys app on any phone: the machine only talks to one thing at a time.</li><li>Keep it within about 10 m of this server.</li></ol>
      <div class="machine-box"><div class="mb-dot ${mm.connected ? "on" : ""}"></div><div class="mb-text"><b>${mm.connected ? `Connected to ${esc(mm.name || "your Barsys")}` : "Looking for your Barsys…"}</b>
        <span>${mm.connected ? "All set. It reconnects by itself if it's switched off and on." : "This usually takes a few seconds once it's on."}</span></div>
        ${mm.connected ? "" : `<div class="mb-actions"><button type="button" class="btn quiet small" data-su="scan" ${suScanning ? "disabled" : ""}>${suScanning ? "Searching…" : "Search for machines"}</button></div>`}</div>
      ${suScan ? (suScan.length ? `<div class="scan-list">${suScan.map((x) => `<div class="scan-row"><div class="grow"><b>${esc(x.name)}</b><span><code>${esc(x.address)}</code></span></div>${x.connected ? `<span class="pill-ok">In use</span>` : `<button type="button" class="btn go small" data-su="use" data-addr="${esc(x.address)}" data-name="${esc(x.name)}">Use this one</button>`}</div>`).join("")}</div>`
        : `<p class="sub">No Barsys found yet. Check it's on and the phone app is closed, then search again.</p>`) : ""}
      ${mm.connected ? "" : `<p class="sub">No machine handy? Skip this step. The bar keeps looking in the background.</p>`}`;
    else if (k === "stations") {
      h = `<h2 id="suTitle">Fill the stations</h2><p class="su-lead">The Barsys has six stations, A to F. How would you like to start?</p>`;
      if (!suMode) h += `<div class="add-choices">
          <button type="button" class="add-choice" data-su="mode" data-mode="theme" style="--c:var(--pink)"><svg viewBox="0 0 48 48" aria-hidden="true"><path d="M8 40 18 10l20 20z" fill="#ff4f8b" stroke="#2a1240" stroke-width="3" stroke-linejoin="round"/><circle cx="34" cy="12" r="3.5" fill="#3ec1ff"/><circle cx="40" cy="22" r="3" fill="#ffd23f"/></svg><b>Pick a party theme</b><span>The bar picks six ingredients and builds the menu. Recommended.</span></button>
          <button type="button" class="add-choice" data-su="mode" data-mode="manual" style="--c:var(--sky)"><svg viewBox="0 0 48 48" aria-hidden="true"><rect x="12" y="6" width="24" height="36" rx="5" fill="#fff" stroke="#2a1240" stroke-width="3"/><path d="M12 26h24" stroke="#2a1240" stroke-width="3"/></svg><b>They're already filled</b><span>Tell the bar what's in each one, and it finds the drinks.</span></button>
        </div>`;
      else if (suMode === "theme") {
        if (!lib) { loadLibrary().then(renderSetup); h += `<p class="sub">Loading themes…</p>`; }
        else if (!suPlan) h += `<div class="theme-grid su-themes">${lib.themes.map((t) => `<button type="button" class="theme-card ${t.id === suTheme ? "on" : ""}" data-su="theme" data-tid="${esc(t.id)}" style="--c:${esc(t.color)}"><b>${esc(t.name)}</b><span>${esc(t.tagline || "")}</span><em>${t.drinks.length} drinks</em></button>`).join("")}</div>
          <p class="sub"><button type="button" class="linkish" data-su="mode" data-mode="">Back to the choices</button></p>`;
        else h += `<p class="su-ok">✓ ${esc(suPlan.name)} is loaded: ${suPlan.added.length} drinks on the menu.</p>
          <p>Now fill the stations at the machine. Pour each one in through its slot on top with a funnel:</p>
          <ol class="todo">${STATIONS.filter((s) => state.stations[s]?.ingredient).map((s) => `<li><b>Station ${s}:</b> ${esc(state.stations[s].ingredient)}</li>`).join("")}</ol>
          <p class="sub"><button type="button" class="linkish" data-help="h-fill">How to fill a station</button></p>`;
      } else {
        h += `<div class="su-stations">${STATIONS.map((s) => `<label class="su-st"><span class="tag">${s}</span><input data-ac data-su-st="${s}" value="${esc(state.stations[s]?.ingredient || "")}" placeholder="Empty" autocomplete="off" autocapitalize="words" role="combobox" aria-expanded="false" aria-label="Station ${s}"></label>`).join("")}</div>
          <p class="sub">Start typing and pick from the list, so names match the recipes.</p>
          <button type="button" class="btn go" data-su="fillmenu" ${loaded.length ? "" : "disabled"}>Put every drink these make on the menu</button>
          <p class="sub"><button type="button" class="linkish" data-su="mode" data-mode="">Back to the choices</button></p>`;
      }
    } else if (k === "prefs") h = `<h2 id="suTitle">A few options</h2>
      <div class="su-pref"><div><b>Units</b><span>How amounts are shown. Each screen can still switch.</span></div>
        <div class="seg two tiny-seg"><button type="button" data-barunit="oz" class="${(state.settings.unit || "oz") === "oz" ? "on" : ""}">oz</button><button type="button" data-barunit="ml" class="${state.settings.unit === "ml" ? "on" : ""}">ml</button></div></div>
      <div class="su-pref"><div><b>Guest names</b><span>Ask who each drink is for, so people know whose drink is in the cup. Handy at parties.</span></div>
        <label class="switch"><input type="checkbox" data-su="askwho" ${state.settings.ask_who ? "checked" : ""}><span>${state.settings.ask_who ? "On" : "Off"}</span></label></div>
      <div class="su-pref"><div><b>Appearance</b><span>For this screen.</span></div>
        <div class="seg two tiny-seg"><button type="button" data-themepick="dark" class="${isDark() ? "on" : ""}">Dark</button><button type="button" data-themepick="light" class="${isDark() ? "" : "on"}">Light</button></div></div>`;
    else if (k === "done") h = `<div class="su-hero">${$(".mark")?.outerHTML || ""}</div>
      <h2 id="suTitle">Your bar is open</h2>
      <p class="su-lead">${state.drinks.length ? `${state.drinks.length} drinks are on the menu.` : "Add drinks any time with New drink on the menu."}</p>
      <ul class="su-list"><li><b>Wall tablet or touchscreen?</b> Open <code>${esc(location.origin)}/?kiosk=1</code> on it once. It stays awake and goes back to the menu when nobody's using it.</li>
        <li><b>Guests</b> just open <code>${esc(location.origin)}</code> on their phone.</li>
        <li><b>Stuck?</b> The <b>How to</b> page covers filling, cleaning and everything else.</li></ul>`;
    $("#suBody").innerHTML = h;
  }
  $("#suNext").onclick = () => { if (SU[su] === "done") return finishSetup(); su = Math.min(su + 1, SU.length - 1); suMode = null; renderSetup(); };
  $("#suBack").onclick = () => { su = Math.max(su - 1, 0); suMode = null; renderSetup(); };
  $("#suLater").onclick = () => { $("#setupDlg").close(); toast("Setup paused. It picks up next time an admin opens the bar."); };
  $("#suSkip").onclick = async () => {
    if (!state.admin) { $("#setupDlg").close(); return; }
    if (!(await ask({ title: "Skip the setup guide?", text: "You can run it again from Maintenance.", ok: "Skip it" }))) return;
    finishSetup();
  };
  $("#btnSetup").onclick = () => openSetup(0);

  // ---------- guest QR code ----------
  const LOCAL = /^(localhost|127\.|0\.0\.0\.0|\[?::1\]?)/i;
  const guestUrl = () => ($("#qrUrl").value.trim() || state?.settings?.guest_url || location.origin).replace(/\/+$/, "") + "/";
  const qrSrc = (u) => "/api/qr.svg?url=" + encodeURIComponent(u);
  function renderQr() {
    if (!state?.admin) return;
    if (document.activeElement !== $("#qrUrl")) $("#qrUrl").value = state.settings?.guest_url || location.origin;
    if (document.activeElement !== $("#qrWifi")) $("#qrWifi").value = state.settings?.wifi_name || "";
    paintQr();
  }
  function paintQr() {
    const u = guestUrl();
    let host = ""; try { host = new URL(u).hostname; } catch { /* half-typed */ }
    $("#qrWarn").classList.toggle("hidden", !LOCAL.test(host));
    if (/^https?:\/\/\S{3,}/.test(u) && $("#qrPreview").dataset.u !== u) { $("#qrPreview").src = qrSrc(u); $("#qrPreview").dataset.u = u; }
  }
  $("#qrUrl").addEventListener("input", paintQr);
  $("#qrUrl").addEventListener("change", () => {
    const v = $("#qrUrl").value.trim().replace(/\/+$/, "");
    if (v && !/^https?:\/\/\S+$/.test(v)) return toast("Start the address with http:// or https://", true);
    act(() => api("PUT", "/api/settings", { guest_url: v === location.origin ? "" : v }));
  });
  $("#qrWifi").addEventListener("change", () => act(() => api("PUT", "/api/settings", { wifi_name: $("#qrWifi").value.trim() })));
  $("#btnQrTest").onclick = () => window.open(guestUrl(), "_blank", "noopener");
  $("#btnQrPrint").onclick = () => {
    const u = guestUrl(), wifi = $("#qrWifi").value.trim();
    let host = ""; try { host = new URL(u).hostname; } catch { return toast("That address doesn't look right", true); }
    if (LOCAL.test(host)) return toast("Use the server's network address first, so phones can reach it", true);
    $("#qsUrl").textContent = u.replace(/^https?:\/\//, "").replace(/\/$/, "");
    $("#qsWifi").textContent = wifi ? `Join the Wi-Fi: ${wifi}` : "";
    $("#qsWifi").classList.toggle("hidden", !wifi);
    const img = $("#qsImg");
    img.onload = () => { img.onload = null; window.print(); };
    img.src = qrSrc(u);
    if (img.complete && img.naturalWidth) { img.onload = null; window.print(); }
  };
  $("#btnOpenLog").onclick = () => show("log");
  $("#setupDlg").addEventListener("cancel", (e) => e.preventDefault());   // Esc shouldn't lose your place
  $("#suBody").addEventListener("change", (e) => {
    const s = e.target.dataset.suSt;
    if (s) act(() => api("PUT", `/api/stations/${s}`, { ingredient: e.target.value }), `Station ${s} saved`);
    if (e.target.dataset.su === "askwho") act(() => api("PUT", "/api/settings", { ask_who: e.target.checked }));
  });
  $("#suBody").addEventListener("click", async (e) => {
    const t = e.target.closest("[data-su]"); if (!t) return;
    const a = t.dataset.su;
    if (a === "setpin") openPin("setup");
    else if (a === "login") openPin("login");
    else if (a === "mode") { suMode = t.dataset.mode || null; suPlan = null; renderSetup(); }
    else if (a === "scan") {
      suScanning = true; renderSetup();
      try { suScan = (await api("POST", "/api/machine/scan")).machines; } catch (err) { toast(err.message, true); }
      suScanning = false; renderSetup();
    } else if (a === "use") act(async () => { await api("POST", "/api/machine/use", { address: t.dataset.addr, name: t.dataset.name }); suScan = null; renderSetup(); }, "Connecting…");
    else if (a === "theme") {
      const th = lib.themes.find((x) => x.id === t.dataset.tid);
      const r = await act(() => api("POST", "/api/plan/apply", { theme: th.id, replace_menu: true }), `${th.name} loaded`);
      if (r) { suPlan = { name: th.name, added: r.added }; renderSetup(); }
    } else if (a === "fillmenu") {
      const r = await act(async () => {
        const sg = await api("GET", "/api/suggest?allow_missing=0");
        const ids = sg.ready.filter((x) => !x.on_menu).map((x) => x.id);
        return ids.length ? api("POST", "/api/menu", { ids }) : { added: [] };
      });
      if (r) toast(r.added.length ? `${r.added.length} drinks added to the menu` : "Nothing new these can make yet. Try adding a mixer.");
    }
  });

  // ---------- party planner (admin) ----------
  let plan = null, planTheme = null, planIds = null, planBusy = false, menuMode = "replace";
  function renderThemes() {
    if (!lib) return;
    $("#themeGrid").innerHTML = lib.themes.map((t) => `<button type="button" class="theme-card ${t.id === planTheme ? "on" : ""}" data-theme="${t.id}" style="--c:${t.color}">
      <b>${esc(t.name)}</b><span>${esc(t.tagline)}</span><em>${t.drinks.length} drinks</em></button>`).join("");
  }
  // the plan is for a saved theme, or for a hand-picked list (from "What can I make with…")
  let planPicks = null;
  const curTheme = () => lib.themes.find((t) => t.id === planTheme) || (planPicks && { id: null, name: "your chosen", drinks: planPicks });
  async function makePlan() {
    if (planBusy) return; planBusy = true;
    const theme = curTheme();
    const r = await act(() => api("POST", "/api/plan", { theme: planTheme, drink_ids: planIds }));
    planBusy = false;
    if (!r) return;
    plan = r; renderPlan(theme);
  }
  function renderPlan(theme, applied) {
    const out = $("#planOut");
    if (!plan || !theme) { out.classList.add("hidden"); return; }
    const byId = Object.fromEntries(plan.drinks.map((d) => [d.id, d]));
    const changes = STATIONS.filter((s) => plan.stations[s].status === "new");
    const head = applied
      ? `<h3>Loaded! Now at the machine:</h3>`
      : `<h3>These six stations make <span class="big">${plan.covered} of ${plan.total}</span> ${esc(theme.name)} drinks</h3>
         <p class="sub">${changes.length ? `${changes.length} station${changes.length > 1 ? "s" : ""} to change.` : "Nothing to change: you're already set up for this."} Tap a drink to leave it out or bring it back.</p>`;
    const st = STATIONS.map((s) => {
      const x = plan.stations[s];
      const tag = x.status === "new" ? (x.was ? `<em class="swap">Swap out ${esc(x.was)}</em>` : `<em class="new">Fill</em>`) : x.status === "keep" ? `<em class="keep">Keep</em>` : `<em>Not needed</em>`;
      return `<div class="plan-st ${x.status}">${bottleSVG(s, x.ingredient)}<b>${esc(x.ingredient || "Empty")}</b>${tag}</div>`;
    }).join("");
    const todo = applied && changes.length ? `<ol class="todo">${changes.map((s) => {
      const x = plan.stations[s];
      return `<li><b>Station ${s}:</b> ${x.was ? `empty out ${esc(x.was)} and clean it, then ` : ""}fill with <b>${esc(x.ingredient)}</b>.</li>`;
    }).join("")}</ol><p class="sub"><button type="button" class="linkish" data-help="h-empty">How to empty a station</button> · <button type="button" class="linkish" data-help="h-clean">How to clean one</button></p>` : applied ? `<p class="sub">No swaps needed. You're ready to pour.</p>` : "";
    const chips = theme.drinks.map((id) => {
      const d = byId[id], lname = lib.drinks.find((x) => x.id === id)?.name || id;
      if (!d) return `<button type="button" class="pd out" data-pdrink="${id}">${esc(lname)}<small>left out</small></button>`;
      return d.missing.length ? `<button type="button" class="pd miss" data-pdrink="${id}">${esc(d.name)}<small>needs ${esc(d.missing.join(", "))}</small></button>`
        : `<button type="button" class="pd ok" data-pdrink="${id}">✓ ${esc(d.name)}</button>`;
    }).join("");
    out.innerHTML = `${head}<div class="plan-stations">${st}</div>${todo}
      ${applied ? "" : `<div class="plan-drinks">${chips}</div>
      <div class="seg two" role="radiogroup" aria-label="Menu">
        <button type="button" role="radio" data-menumode="replace" class="${menuMode === "replace" ? "on" : ""}" aria-checked="${menuMode === "replace"}">Replace the menu</button>
        <button type="button" role="radio" data-menumode="add" class="${menuMode === "add" ? "on" : ""}" aria-checked="${menuMode === "add"}">Add to the menu</button>
      </div>
      <p class="sub">${menuMode === "replace" ? "Only this theme's drinks will show. Your own recipes are kept in the drink library." : "Keeps what's on the menu now, and takes off library drinks these stations can't make."}</p>
      <div class="row-end"><button type="button" class="btn quiet" id="planCancel">Cancel</button><button type="button" class="btn go" id="planApply">Load this menu</button></div>`}`;
    out.classList.remove("hidden");
  }
  async function applyPlan() {
    const theme = curTheme();
    const changes = STATIONS.filter((s) => plan.stations[s].status === "new");
    if (changes.length && !(await ask({ title: theme.id ? `Load ${theme.name}?` : "Load these drinks?", text: `This renames ${changes.length} station${changes.length > 1 ? "s" : ""} and ${menuMode === "replace" ? "replaces" : "updates"} the menu. You'll need to empty and refill ${changes.length > 1 ? "them" : "it"} at the machine.`, ok: "Load this menu" }))) return;
    const r = await act(() => api("POST", "/api/plan/apply", { theme: planTheme, drink_ids: planIds, tidy: true, replace_menu: menuMode === "replace" }), theme.id ? `${theme.name} menu loaded` : "Menu loaded");
    if (!r) return;
    plan = r; renderPlan(theme, true);
    toast(menuMode === "replace" ? `Fresh menu: ${r.added.length} drinks` : `${r.added.length} added to the menu${r.removed.length ? `, ${r.removed.length} taken off` : ""}`);
  }

  // ---------- stations (admin) ----------
  function ago(ts) {
    const h = (Date.now() / 1000 - ts) / 3600;
    if (h < 1) return "less than an hour ago";
    if (h < 24) return `${Math.floor(h)} hour${h >= 2 ? "s" : ""} ago`;
    const d = Math.floor(h / 24); return `${d} day${d > 1 ? "s" : ""} ago`;
  }
  function bottleStatus(s) {
    const st = state.stations[s] || {};
    if (!st.ingredient) return `<p class="b-status">Empty</p>`;
    const when = st.loaded_at ? `Loaded ${ago(st.loaded_at)}` : "";
    if (st.stale) return `<p class="b-status warn">${esc(when)}. Fresh ingredient: clean this station and refill it. <button type="button" class="linkish" data-refilled="${s}">I've cleaned and refilled it</button></p>`;
    return `<p class="b-status">${esc(when)}${st.perishable ? ". Fresh ingredient, clean within 24 hours" : ""}</p>`;
  }
  function renderBottles() {
    $("#bottleList").innerHTML = STATIONS.map((s) => {
      const ing = state.stations[s]?.ingredient || "";
      return `<div class="bottle-row ${state.stations[s]?.stale ? "stale" : ""}">${bottleSVG(s, ing)}<label for="bot-${s}">Station ${s}
        <input id="bot-${s}" data-bottle="${s}" data-ac value="${esc(ing)}" placeholder="Empty, tap to choose" autocomplete="off" autocapitalize="words" enterkeyhint="done" role="combobox" aria-expanded="false"></label>
        ${bottleStatus(s)}</div>`;
    }).join("");
  }

  // ---------- maintenance (admin) ----------
  function renderMaint() {
    const max = state.limits.station_ml, cap = state.limits.capacity_ml || 750;
    $("#pumpGrid").innerHTML = STATIONS.map((s) => {
      const ing = state.stations[s]?.ingredient, v = pumpMl[s] ?? 10;
      return `<div class="pump" data-pump="${s}" style="--lc:${ingColor(ing)}">
        <div class="pump-head"><div class="tag">${s}</div><div class="nm">${esc(ing || "Empty")}</div><span class="pstate">Idle</span></div>
        <div class="pump-run">${stepperHTML(v, 1, cap, 5, `Pump ${s} millilitres`, `data-pump-ml="${s}"`)}
          <button class="btn go" type="button" data-run="${s}">Run</button></div>
        <div class="quick">${(unit === "oz" ? [0.25, 0.5, 1, 2].map((o) => Math.round(o * OZ)) : [2, 5, 15, 30, 60]).map((q) => `<button type="button" data-quick="${s}" data-ml="${q}">${fmt(q)}</button>`).join("")}<button type="button" class="drain" data-quick="${s}" data-ml="${cap}" title="A full station's worth: empties it">Drain</button></div>
      </div>`;
    }).join("");
    $("#multiList").innerHTML = STATIONS.map((s) => {
      const ing = state.stations[s]?.ingredient, v = multi[s] || 0;
      return `<div class="mix-row" style="--lc:${ingColor(ing)}"><div class="tag">${s}</div>
        <div class="mid"><div class="nm">${esc(ing || "Empty")}</div><input type="range" min="0" max="${Math.min(max, 150)}" step="1" value="${v}" data-multi="${s}" aria-label="Pump ${s} millilitres"></div>
        <div class="ml">${fmt(v)}</div></div>`;
    }).join("");
    $$("#multiList input[type=range]").forEach((el) => rangeStyle(el, +el.value, Math.min(max, 150), ingColor(state.stations[el.dataset.multi]?.ingredient)));
    $("#cmdGrid").innerHTML = (state.maint_commands || []).map((c) => `<button type="button" class="cmd" data-cmd="${esc(c.key)}"><b>${esc(c.label)}</b><i>${esc(c.help)}</i><span>${esc(c.command)}</span></button>`).join("") +
      `<button type="button" class="cmd" data-reconnect="1"><b>Reconnect Bluetooth</b><i>Drops the link and connects again. Try this if the machine stops answering.</i><span>no command sent</span></button>`;
    const chips = ["202", "227,406", "227,222", "208100", "227,1,10", "200,1,10,2,10,0,0,0,0,0,0,0,0,0,0", ...(state.maint_commands || []).map((c) => c.command)];
    $("#chips").innerHTML = [...new Set(chips)].map((c) => `<button type="button" data-chip="${esc(c)}">${esc(c.length > 22 ? c.slice(0, 20) + "…" : c)}</button>`).join("");
    $("#btnChangePin").classList.toggle("hidden", !!state.pin_from_env);
    $("#wakeToggle").checked = wakeWanted();
    $$("#pumpGrid .stepper").forEach(syncStepper);
    renderPumpStates(); updateMultiTotal(); renderMachine();
    $$("#barUnit [data-barunit]").forEach((b) => b.classList.toggle("on", b.dataset.barunit === (state.settings?.unit || "oz")));
    $("#askWho").checked = askWho();
    const g = names().length;
    $("#btnNewParty").disabled = !g;
    $("#guestNote").textContent = g ? `${g} name${g === 1 ? "" : "s"} saved: ${names().slice(0, 12).join(", ")}${g > 12 ? "…" : ""}. Start a new party to clear them on every screen.` : askWho() ? "No names yet. Guests add their own with + Name." : "";
  }
  function renderPumpStates() {
    if (!state?.admin) return;
    const pumps = m().pumps || {}, on = m().connected;
    $$("#pumpGrid .pump").forEach((el) => {
      const st = pumps[el.dataset.pump] || "idle";
      el.classList.toggle("active", st === "active"); el.classList.toggle("done", st === "done");
      el.querySelector(".pstate").textContent = st === "active" ? "Running" : st === "done" ? "Finished" : "Idle";
    });
    $$("#view-maint [data-run], #rawForm button, #cmdGrid .cmd:not([data-reconnect]), #btnEstop").forEach((b) => (b.disabled = !on));
  }
  function updateMultiTotal() {
    if (!state?.admin) return;
    const t = STATIONS.reduce((a, s) => a + (multi[s] || 0), 0);
    $("#multiTotal").textContent = fmt(t);
    $("#btnMulti").disabled = !t || !m().connected || t > state.limits.drink_ml;
  }
  // Logs follow the newest line by default. Scrolling up pauses that; scrolling back to the
  // bottom (or ticking Follow) resumes it.
  const follow = { log: true, maintLog: true };
  const followBox = (id) => $(`[data-follow="${id}"]`);
  function toBottom(el) { el.scrollTop = el.scrollHeight; }
  for (const id of Object.keys(follow)) {
    const el = $("#" + id);
    el.addEventListener("scroll", () => {
      if (!el.clientHeight) return;                       // hidden page
      follow[id] = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
      followBox(id).checked = follow[id];
    }, { passive: true });
    followBox(id).addEventListener("change", (e) => { follow[id] = e.target.checked; if (follow[id]) toBottom(el); });
  }
  function renderLog() {
    if (!state?.admin) return;
    for (const el of [$("#log"), $("#maintLog")]) {
      el.innerHTML = state.log.map((e) => {
        const t = new Date(e.ts * 1000).toLocaleTimeString();
        const arrow = e.dir === "tx" ? "→" : e.dir === "rx" ? "←" : "•";
        return `<div class="${esc(e.dir)}">${t} ${arrow} ${esc(e.text)}${e.meaning ? "  (" + esc(e.meaning) + ")" : ""}</div>`;
      }).join("");
      if (follow[el.id]) toBottom(el);
    }
  }

  // ---------- recipe editor ----------
  function ingRow(i = { ingredient: "", ml: 30 }) {
    const d = document.createElement("div"); d.className = "e-ing";
    d.innerHTML = `<input placeholder="Ingredient" data-ac value="${esc(i.ingredient)}" required maxlength="60" aria-label="Ingredient" autocomplete="off" autocapitalize="words" role="combobox" aria-expanded="false">
      ${stepperHTML(i.ml, 1, state.limits.station_ml, 5, "Millilitres")}
      <button type="button" class="x2" aria-label="Remove">×</button>`;
    d.querySelector(".x2").onclick = () => d.remove();
    $("#eIngs").appendChild(d);
    syncStepper(d.querySelector(".stepper"));
  }
  function handRow(h = { item: "", note: "", when: "after" }, focus = false) {
    const r = document.createElement("div"); r.className = "e-hand-row";
    r.innerHTML = `<input class="h-item" placeholder="Ice, soda water, lime wedge…" maxlength="40" value="${esc(h.item)}" aria-label="By-hand ingredient">
      <input class="h-note" placeholder="How much or what to do" maxlength="100" value="${esc(h.note || "")}" aria-label="Note">
      <div class="seg tiny" role="radiogroup" aria-label="When">
        <button type="button" role="radio" data-when="before" class="${h.when === "before" ? "on" : ""}">Before</button>
        <button type="button" role="radio" data-when="after" class="${h.when !== "before" ? "on" : ""}">After</button></div>
      <button type="button" class="x2" aria-label="Remove">×</button>`;
    r.querySelector(".x2").onclick = () => r.remove();
    r.querySelectorAll("[data-when]").forEach((b) => (b.onclick = () => r.querySelectorAll("[data-when]").forEach((x) => x.classList.toggle("on", x === b))));
    $("#eHand").appendChild(r);
    if (focus) r.querySelector(h.item ? ".h-note" : ".h-item").focus();
  }
  const HAND_PRESETS = {
    rocks: [{ item: "Ice", note: "Fill your glass while it mixes", when: "before" }],
    tall: [{ item: "Ice", note: "Fill a tall glass while it mixes", when: "before" }],
    chill: [{ item: "Ice", note: "Chill your glass with ice and water while it mixes; tip it out before pouring", when: "before" }],
    top: [{ item: "", note: "Top up", when: "after" }],
    garnish: [{ item: "", note: "Garnish", when: "after" }],
    blank: [{ item: "", note: "", when: "after" }],
  };
  let editCtx = "menu", editPrev = null;
  function openEditor(d, ctx = "menu") {
    editCtx = ctx; editPrev = d || null;
    editingId = d ? d.id : null;
    editColor = d ? d.color : SWATCHES[Math.floor(Math.random() * SWATCHES.length)];
    $("#eTitle").textContent = d ? "Edit drink" : "New drink";
    $("#eName").value = d ? d.name : "";
    $("#eDesc").value = d?.description || "";
    $("#eExtra").value = d?.extra || "";
    $("#eHand").innerHTML = "";
    (d?.hand || []).forEach((h) => handRow(h));
    $("#eIngs").innerHTML = "";
    (d ? d.ingredients : [undefined, undefined]).forEach(ingRow);
    renderSwatches();
    // where it lives: new recipes choose; built-ins always stay in the library
    $("#eMenuRow").classList.toggle("hidden", !!d);
    $("#eMenu").checked = ctx === "menu";
    $("#eLib").checked = d ? d.in_library !== false : true;
    $("#eLib").disabled = !!d?.builtin;
    $("#eLibRow").classList.toggle("hidden", !!d?.builtin);
    eLibNote();
    $("#eRemove").classList.toggle("hidden", !(d && d.on_menu !== false && ctx === "menu"));
    $("#eReset").classList.toggle("hidden", !d?.edited);
    $("#eDelete").classList.toggle("hidden", !d);
    $("#editDlg").showModal();
  }
  function renderSwatches() {
    const list = SWATCHES.includes(editColor) ? SWATCHES : [editColor, ...SWATCHES];
    $("#eColors").innerHTML = list.map((c) => `<button type="button" data-color="${c}" style="--c:${c}" class="${c === editColor ? "on" : ""}" aria-label="Colour ${c}"></button>`).join("");
  }

  // ---------- PIN pad ----------
  let pinMode = "login", pinBuf = "", pinFirst = "";
  function openPin(mode) {
    pinMode = mode; pinBuf = ""; pinFirst = "";
    const copy = { login: ["Admin", "Enter the admin PIN"], setup: ["Set up admin", "Choose a PIN of 4 to 8 digits"], change: ["Change PIN", "Choose a new PIN"] }[mode];
    $("#pinTitle").textContent = copy[0]; $("#pinSub").textContent = copy[1];
    drawPin(); $("#pinDlg").showModal();
  }
  function drawPin() {
    const n = Math.max(4, pinBuf.length);
    $("#pinDots").innerHTML = Array.from({ length: n }, (_, i) => `<i class="${i < pinBuf.length ? "f" : ""}"></i>`).join("");
  }
  function pinShake(msg) {
    $("#pinSub").textContent = msg; pinBuf = ""; drawPin();
    const d = $("#pinDots"); d.classList.remove("shake"); void d.offsetWidth; d.classList.add("shake");
  }
  async function pinSubmit() {
    if (pinBuf.length < 4) return pinShake("Use at least 4 digits");
    if (pinMode === "login") {
      try { await api("POST", "/api/admin/login", { pin: pinBuf }); $("#pinDlg").close(); toast("Admin unlocked"); reconnect(); }
      catch (e) { pinShake(e.message); }
      return;
    }
    if (!pinFirst) { pinFirst = pinBuf; pinBuf = ""; $("#pinSub").textContent = "Type it once more to confirm"; return drawPin(); }
    if (pinFirst !== pinBuf) { pinFirst = ""; return pinShake("Those didn't match. Start again."); }
    try {
      await api("POST", pinMode === "setup" ? "/api/admin/setup" : "/api/admin/pin", { pin: pinBuf });
      $("#pinDlg").close(); toast(pinMode === "setup" ? "Admin PIN set" : "PIN changed"); reconnect();
    } catch (e) { pinShake(e.message); }
  }
  $("#pad").innerHTML = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "clear", "0", "enter"].map((k) =>
    `<button type="button" data-k="${k}" class="${k === "enter" ? "enter" : k === "clear" ? "clear" : ""}">${k === "enter" ? "OK" : k === "clear" ? "Clear" : k}</button>`).join("");
  $("#pad").onclick = (e) => {
    const k = e.target.closest("button")?.dataset.k; if (!k) return;
    if (k === "clear") pinBuf = ""; else if (k === "enter") return pinSubmit(); else if (pinBuf.length < 8) pinBuf += k;
    drawPin();
  };
  $("#pinDlg").addEventListener("keydown", (e) => {
    if (/^\d$/.test(e.key) && pinBuf.length < 8) { pinBuf += e.key; drawPin(); }
    else if (e.key === "Backspace") { pinBuf = pinBuf.slice(0, -1); drawPin(); }
    else if (e.key === "Enter") { e.preventDefault(); pinSubmit(); }
  });

  // ---------- views ----------
  function show(v) {
    if (v === "bottles" && state?.admin) { if (!lib) loadLibrary().then(() => { renderThemes(); renderParty(); }); else renderThemes(); }
    if (v === "library" && state?.admin) { if (lib) renderLibPage(); refreshLibrary(); }
    const again = view === v;   // tapping the tab you're on goes back to the top
    view = v;
    $$(".view").forEach((s) => s.classList.toggle("on", s.id === "view-" + v));
    $("#view-" + v)?.scrollTo({ top: 0, behavior: again ? "smooth" : "instant" });
    $$("#nav button").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
    if (v === "log" || v === "maint") requestAnimationFrame(() => {
      const el = $(v === "log" ? "#log" : "#maintLog");
      if (follow[el.id]) toBottom(el);
    });
    window.scrollTo({ top: 0, behavior: again ? "smooth" : "instant" });
    if (v === "drinks" && state && paged()) requestAnimationFrame(renderDrinks);
    if (v === "maint" && state?.admin) loadKeys();
  }

  // ---------- wake lock / kiosk ----------
  const params = new URLSearchParams(location.search);
  if (params.has("kiosk")) localStorage.setItem("barsys.kiosk", params.get("kiosk") === "0" ? "0" : "1");
  const kiosk = localStorage.getItem("barsys.kiosk") === "1";
  const wakeWanted = () => kiosk || localStorage.getItem("barsys.wake") === "1";
  let wakeLock = null;
  async function applyWake() {
    try {
      if (wakeWanted() && "wakeLock" in navigator && document.visibilityState === "visible" && !wakeLock) {
        wakeLock = await navigator.wakeLock.request("screen");
        wakeLock.addEventListener("release", () => (wakeLock = null));
      } else if (!wakeWanted() && wakeLock) { await wakeLock.release(); wakeLock = null; }
    } catch (e) { /* refused, e.g. battery saver */ }
  }
  document.addEventListener("visibilitychange", applyWake);
  if (kiosk) {
    document.body.classList.add("kiosk");
    document.addEventListener("contextmenu", (e) => e.preventDefault());
    let idle;
    const resetIdle = () => {
      clearTimeout(idle);
      idle = setTimeout(() => {
        if (state && BUSY.includes(m().phase)) return resetIdle();
        $$("dialog[open]:not(#setupDlg)").forEach((d) => d.close()); page = 0; picked = ""; renderWho(); show("drinks");
      }, 90000);
    };
    ["pointerdown", "keydown"].forEach((ev) => document.addEventListener(ev, resetIdle, { passive: true }));
    resetIdle();
  }
  applyWake();

  // ---------- events ----------
  $("#nav").onclick = (e) => { const b = e.target.closest("button"); if (b) show(b.dataset.view); };
  $("#btnAdmin").onclick = () => {
    if (state?.admin) return toggleAdminMenu();
    openPin(state && !state.admin_configured ? "setup" : "login");
  };
  // Signed in, the gear opens a short menu: settings, the party page, the setup guide and Sign out.
  function toggleAdminMenu() {
    const m = $("#adminMenu");
    if (m.matches(":popover-open")) return m.hidePopover();
    const r = $("#btnAdmin").getBoundingClientRect();
    m.style.top = r.bottom + 8 + "px";
    m.style.right = Math.max(8, innerWidth - r.right) + "px";
    m.showPopover();
    $("#btnAdmin").setAttribute("aria-expanded", "true");
    m.querySelector("button").focus();
  }
  $("#adminMenu").addEventListener("toggle", (e) => { if (e.newState === "closed") $("#btnAdmin").setAttribute("aria-expanded", "false"); });
  document.addEventListener("pointerdown", (e) => {
    const m = $("#adminMenu");
    if (m.matches(":popover-open") && !m.contains(e.target) && !$("#btnAdmin").contains(e.target)) m.hidePopover();
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#adminMenu").matches(":popover-open")) { $("#adminMenu").hidePopover(); $("#btnAdmin").focus(); } });
  $("#adminMenu").onclick = (e) => {
    const a = e.target.closest("[data-am]")?.dataset.am; if (!a) return;
    $("#adminMenu").hidePopover();
    if (a === "logout") signOut();
    else if (a === "setup") openSetup(0);
    else show(a);
  };
  async function signOut() { await act(() => api("POST", "/api/admin/logout"), "Signed out. Guests see just the menu now."); show("drinks"); reconnect(); }
  $$("dialog [data-close]").forEach((b) => (b.onclick = () => b.closest("dialog").close()));
  $$("dialog:not(#setupDlg)").forEach((d) => d.addEventListener("click", (e) => { if (e.target === d) d.close(); }));
  $("#drinkDlg").addEventListener("close", () => (openDrink = null));

  document.addEventListener("click", (e) => {
    const t = e.target.closest("button"); if (!t || !state) return;
    if (t.dataset.sd && e.detail === 0) stepOnce(t);   // keyboard Enter/Space on a stepper button
    else if (t.dataset.drink) openDetail(t.dataset.drink);
    else if (t.id === "btnNewDrink") $("#addDlg").showModal();
    else if (t.dataset.addpick) { $("#addDlg").close(); t.dataset.addpick === "new" ? openEditor(null, "menu") : t.dataset.addpick === "suggest" ? openSuggest(false) : $("#btnLibrary").click(); }
    else if (t.dataset.sugdrop !== undefined) { sugHave.splice(+t.dataset.sugdrop, 1); renderSuggest(); runSuggest(); }
    else if (t.dataset.sugadd) act(async () => { const r = await api("POST", "/api/menu", { ids: [t.dataset.sugadd] }); runSuggest(); refreshLibrary(); return r; }, "Added to the menu");
    else if (t.dataset.sugall) act(async () => { const ids = sugRes.ready.filter((x) => !x.on_menu).map((x) => x.id); const r = await api("POST", "/api/menu", { ids }); runSuggest(); refreshLibrary(); toast(`Added ${r.added.length} drinks`); });
    else if (t.dataset.sugplan) {
      planIds = sugRes.ready.map((x) => x.id); planPicks = [...planIds]; $("#sugDlg").close();
      (lib ? Promise.resolve() : loadLibrary()).then(async () => {
        planTheme = null; show("bottles");
        const r = await act(() => api("POST", "/api/plan", { drink_ids: planIds }));
        if (r) { plan = r; renderPlan(curTheme()); setTimeout(() => $("#planOut").scrollIntoView({ behavior: "smooth" }), 30); }
      });
    }
    else if (t.dataset.ltab) { lpTab = t.dataset.ltab; renderLibPage(); }
    else if (t.dataset.lpf) { lpFilter = t.dataset.lpf; renderLibRecipes(); }
    else if (t.dataset.lpon) act(async () => { const r = await api("POST", "/api/menu", { ids: [t.dataset.lpon] }); refreshLibrary(); return r; }, "Added to the menu");
    else if (t.dataset.lpoff) act(async () => { const r = await api("DELETE", `/api/menu/${t.dataset.lpoff}`); refreshLibrary(); return r; }, "Taken off the menu");
    else if (t.dataset.lpedit) openEditor(lib.drinks.find((d) => d.id === t.dataset.lpedit), "library");
    else if (t.dataset.ltedit) openTheme(lib.themes.find((x) => x.id === t.dataset.ltedit));
    else if (t.dataset.ltload) { planTheme = t.dataset.ltload; planIds = null; show("bottles"); renderThemes(); makePlan(); setTimeout(() => $("#planner").scrollIntoView({ behavior: "smooth" }), 30); }
    else if (t.dataset.tcolor) { tColor = t.dataset.tcolor; renderThemeEditor(); }
    else if (t.dataset.tadd) { tIds.push(t.dataset.tadd); renderThemeEditor(); }
    else if (t.dataset.tdrop !== undefined) { tIds.splice(+t.dataset.tdrop, 1); renderThemeEditor(); }
    else if (t.dataset.tup !== undefined) { const n = +t.dataset.tup; [tIds[n - 1], tIds[n]] = [tIds[n], tIds[n - 1]]; renderThemeEditor(); }
    else if (t.dataset.themepick) setTheme(t.dataset.themepick);
    else if (t.dataset.barunit) act(() => api("PUT", "/api/settings", { unit: t.dataset.barunit }), `Bar default: ${t.dataset.barunit}`);
    else if (t.dataset.who !== undefined && t.classList.contains("who-chip")) setWho(t.dataset.who === who() ? "" : t.dataset.who);
    else if (t.id === "whoAdd") {
      ask({ title: "Who's drinking?", text: "Add a name once and tap it next time.", ok: "Add", input: { placeholder: "Name" } })
        .then((n) => { n = (n || "").slice(0, 30); if (n) setWho(n); });
    }
    else if (t.dataset.page) turnPage(+t.dataset.page);
    else if (t.dataset.mscan) scanMachines();
    else if (t.dataset.muse) {
      const addr = t.dataset.muse, name = t.dataset.mname;
      ask({ title: `Use ${name}?`, text: `The bar disconnects from the current machine (if any), connects to ${addr} and remembers it.`, ok: "Use this one" })
        .then((y) => y && act(async () => { const r = await api("POST", "/api/machine/use", { address: addr, name }); scanResults = null; renderMachine(); return r; }, `Connecting to ${name}`));
    }
    else if (t.dataset.mforget) {
      ask({ title: "Forget this machine?", text: state.machine.configured ? "The bar goes back to the machine set in BARSYS_ADDRESS." : "The bar disconnects and connects to the first Barsys it finds, then remembers that one.", ok: "Forget it", danger: true })
        .then((y) => y && act(() => api("POST", "/api/machine/forget"), "Machine forgotten"));
    }
    else if (t.dataset.note === "themes") $("#btnThemes").click();
    else if (t.dataset.note === "library") $("#btnLibrary").click();
    else if (t.dataset.note === "stations") show("bottles");
    else if (t.dataset.note === "mix") show("mix");
    else if (t.dataset.drain) {
      const s = t.dataset.drain, cap = state.limits.capacity_ml || 750;
      act(() => pourWithCup((cup) => api("POST", "/api/maint/pump", { station: s, ml: cap, cup_ready: cup })).then((r) => (r && toast(`Draining ${s}: put a jug on the tray`), r)));
    }
    else if (t.dataset.hq) HAND_PRESETS[t.dataset.hq].forEach((h, i, a) => handRow({ ...h }, i === a.length - 1 && !h.item));
    else if (t.dataset.menumode) { menuMode = t.dataset.menumode; renderPlan(curTheme()); }
    else if (t.dataset.revoke) {
      const id = t.dataset.revoke;
      ask({ title: `Revoke the key for ${t.dataset.name}?`, text: "Anything using it stops working straight away.", ok: "Revoke", danger: true })
        .then((y) => y && act(async () => { await api("DELETE", `/api/keys/${id}`); $("#newKey").classList.add("hidden"); loadKeys(); }, "Key revoked"));
    }
    else if (t.dataset.libf) { libFilter = t.dataset.libf; renderLibrary(); }
    else if (t.dataset.libadd) act(async () => { const r = await api("POST", "/api/menu", { ids: [t.dataset.libadd] }); await loadLibrary(); return r; }, "Added to the menu");
    else if (t.dataset.theme) { planTheme = t.dataset.theme; planIds = null; planPicks = null; renderThemes(); makePlan(); }
    else if (t.dataset.pdrink) {
      const theme = curTheme(), id = t.dataset.pdrink;
      const cur = planIds || [...theme.drinks];
      planIds = cur.includes(id) ? cur.filter((x) => x !== id) : theme.drinks.filter((x) => x === id || cur.includes(x));
      if (!planIds.length) { planIds = cur; return toast("Keep at least one drink", true); }
      makePlan();
    }
    else if (t.id === "planApply") applyPlan();
    else if (t.id === "planCancel") { plan = null; planTheme = null; planIds = null; renderThemes(); $("#planOut").classList.add("hidden"); }
    else if (t.dataset.refilled) act(() => api("POST", `/api/stations/${t.dataset.refilled}/refilled`), `Station ${t.dataset.refilled} marked fresh`);
    else if (t.dataset.help) { show("help"); setTimeout(() => document.getElementById(t.dataset.help)?.scrollIntoView({ behavior: "smooth", block: "start" }), 30); }
    else if (t.dataset.color) { editColor = t.dataset.color; renderSwatches(); }
    else if (t.dataset.run) {
      const s = t.dataset.run, ml = +$(`[data-pump-ml="${s}"]`).dataset.ml;
      if (!(ml > 0)) return toast("Enter an amount", true);
      act(() => pourWithCup((cup) => api("POST", "/api/maint/pump", { station: s, ml, cup_ready: cup })).then((r) => (r && toast(`Pump ${s}: ${fmt(ml)} sent`), r)));
    }
    else if (t.dataset.quick) { const inp = $(`[data-pump-ml="${t.dataset.quick}"]`); inp.dataset.ml = t.dataset.ml; inp.value = toDisp(+t.dataset.ml); pumpMl[t.dataset.quick] = +t.dataset.ml; syncStepper(inp.closest(".stepper")); }
    else if (t.dataset.cmd) act(() => api("POST", "/api/maint/command", { key: t.dataset.cmd }), "Sent");
    else if (t.dataset.reconnect) act(() => api("POST", "/api/maint/reconnect"), "Reconnecting");
    else if (t.dataset.chip) { $("#rawCmd").value = t.dataset.chip; $("#rawCmd").focus(); }
  });

  $("#dSize").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    scale = parseFloat(b.dataset.scale);
    const d = state.drinks.find((x) => x.id === openDrink); if (d) fillDetail(d);
    renderDrinks();
  };
  $("#dMake").onclick = async () => {
    const id = openDrink; if (!id) return;
    const r = await act(() => pourWithCup((cup) => api("POST", `/api/pour/drink/${id}`, { scale, who: who(), cup_ready: cup })));
    if (r) { $("#drinkDlg").close(); overlayOpen = true; renderPour(); setWho(""); }
  };
  $("#dEdit").onclick = () => { const d = state.drinks.find((x) => x.id === openDrink); $("#drinkDlg").close(); openEditor(d); };

  $("#pourStop").onclick = () => act(() => api("POST", "/api/cancel"), "Stopped");
  $("#pourOk").onclick = () => { overlayOpen = false; act(() => api("POST", "/api/dismiss")); renderPour(); };
  $("#pourHide").onclick = () => { overlayOpen = false; renderPour(); };
  $("#mini").onclick = () => { overlayOpen = true; renderPour(); };

  $("#mixList").addEventListener("input", (e) => {
    const s = e.target.dataset.mix; if (!s) return;
    mix[s] = parseInt(e.target.value, 10);
    rangeStyle(e.target, mix[s], +e.target.max, ingColor(state.stations[s]?.ingredient));
    e.target.closest(".mix-row").querySelector(".ml").textContent = fmt(mix[s]);
    drawMixGlass(); updateMixTotal();
  });
  $("#btnMix").onclick = async () => {
    const portions = STATIONS.filter((s) => mix[s] > 0).map((s) => ({ station: s, ml: mix[s] }));
    const r = await act(() => pourWithCup((cup) => api("POST", "/api/pour/custom", { portions, who: who(), name: $("#mixName").value.trim() || "Custom mix", cup_ready: cup })));
    if (r) { overlayOpen = true; renderPour(); setWho(""); }
  };
  $("#btnMixClear").onclick = () => { STATIONS.forEach((s) => (mix[s] = 0)); renderMix(); };

  $("#bottleList").addEventListener("change", (e) => {
    const s = e.target.dataset.bottle; if (!s) return;
    if (norm(e.target.value) === norm(state.stations[s]?.ingredient)) return;
    act(() => api("PUT", `/api/stations/${s}`, { ingredient: e.target.value }), `Station ${s} saved`);
  });
  $("#bottleList").addEventListener("keydown", (e) => { if (e.key === "Enter") e.target.blur(); });

  $("#pumpGrid").addEventListener("input", (e) => { const s = e.target.dataset.pumpMl; if (s) pumpMl[s] = +e.target.dataset.ml; });
  $("#multiList").addEventListener("input", (e) => {
    const s = e.target.dataset.multi; if (!s) return;
    multi[s] = parseInt(e.target.value, 10);
    rangeStyle(e.target, multi[s], +e.target.max, ingColor(state.stations[s]?.ingredient));
    e.target.closest(".mix-row").querySelector(".ml").textContent = fmt(multi[s]);
    updateMultiTotal();
  });
  $("#btnMulti").onclick = () => {
    const portions = STATIONS.filter((s) => multi[s] > 0).map((s) => ({ station: s, ml: multi[s] }));
    act(() => pourWithCup((cup) => api("POST", "/api/maint/pour", { portions, cup_ready: cup })).then((r) => (r && toast("Sent"), r)));
  };
  $("#btnEstop").onclick = () => act(async () => {
    try { await api("POST", "/api/maint/command", { key: "stop" }); } finally { await api("POST", "/api/maint/command", { key: "reset" }); }
  }, "Emergency stop sent");
  $("#rawForm").onsubmit = (e) => {
    e.preventDefault(); const c = $("#rawCmd").value.trim(); if (!c) return;
    act(() => api("POST", "/api/maint/raw", { command: c })); $("#rawCmd").value = "";
  };
  $("#wakeToggle").onchange = (e) => { localStorage.setItem("barsys.wake", e.target.checked ? "1" : "0"); applyWake(); };
  $("#btnFull").onclick = () => (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen?.());
  $("#btnChangePin").onclick = () => openPin("change");
  $("#btnLogout").onclick = signOut;

  function eLibNote() {
    const lib_ = $("#eLib").checked, menu = editingId ? editPrev?.on_menu : $("#eMenu").checked;
    $("#eLibNote").textContent = !lib_ && !menu ? "Pick at least one: the menu or the library." :
      !lib_ ? "Menu only: it's deleted when it comes off the menu." : "";
  }
  $("#eLib").onchange = eLibNote; $("#eMenu").onchange = eLibNote;
  $("#editForm").onsubmit = (e) => {
    e.preventDefault();
    const ingredients = $$("#eIngs .e-ing").map((r) => { const [n, q] = r.querySelectorAll("input"); return { ingredient: n.value.trim(), ml: +q.dataset.ml }; }).filter((i) => i.ingredient && i.ml > 0);
    if (!ingredients.length) return toast("Add at least one ingredient", true);
    const prev = editPrev;
    const hand = $$("#eHand .e-hand-row").map((r) => ({ item: r.querySelector(".h-item").value.trim(), note: r.querySelector(".h-note").value.trim(), when: r.querySelector("[data-when].on")?.dataset.when || "after" })).filter((h) => h.item);
    const body = { name: $("#eName").value.trim(), description: $("#eDesc").value.trim(), extra: $("#eExtra").value.trim(), hand,
      serve: prev?.serve || "none", zero_proof: !!prev?.zero_proof, color: editColor, ingredients,
      on_menu: editingId ? !!prev?.on_menu : $("#eMenu").checked, in_library: $("#eLib").checked };
    if (!body.on_menu && !body.in_library) return toast("Put it on the menu, keep it in the library, or both", true);
    act(async () => { await api(editingId ? "PUT" : "POST", editingId ? `/api/recipes/${editingId}` : "/api/recipes", body); $("#editDlg").close(); refreshLibrary(); }, "Saved");
  };
  $("#eRemove").onclick = () => {
    const menuOnly = editPrev && editPrev.in_library === false;
    const go = () => act(async () => { await api("DELETE", `/api/menu/${editingId}`); $("#editDlg").close(); refreshLibrary(); }, menuOnly ? "Removed and deleted" : "Taken off the menu");
    if (!menuOnly) return go();
    ask({ title: "Take it off the menu?", text: "This recipe isn't kept in the library, so it will be deleted. Tick \"Keep it in the drink library\" first to keep it.", ok: "Remove and delete", danger: true }).then((y) => y && go());
  };
  $("#eReset").onclick = async () => {
    if (!(await ask({ title: "Undo your changes?", text: "The recipe goes back to the built-in version.", ok: "Undo changes" }))) return;
    act(async () => { await api("POST", `/api/recipes/${editingId}/reset`); $("#editDlg").close(); refreshLibrary(); }, "Back to the original");
  };
  $("#eAdd").onclick = () => ingRow();
  $("#eDelete").onclick = async () => {
    if (!editingId || !(await ask({ title: "Delete this recipe everywhere?", text: "It comes off the menu and out of the library and every theme." + (editPrev?.builtin ? " Built-in recipes can be brought back from the Library page." : ""), ok: "Delete everywhere", danger: true }))) return;
    act(async () => { await api("DELETE", `/api/recipes/${editingId}`); $("#editDlg").close(); refreshLibrary(); }, "Deleted");
  };

  $("#btnUnit").onclick = () => setUnit(unit === "ml" ? "oz" : "ml");
  $("#btnTheme").onclick = () => setTheme(isDark() ? "light" : "dark");
  paintTheme();
  $("#btnLibrary").onclick = async () => { await loadLibrary(); if (lib) { if (!lib.drinks.some((d) => !d.missing.length)) libFilter = "all"; renderLibrary(); $("#libDlg").showModal(); } };
  $("#askWho").onchange = (e) => act(() => api("PUT", "/api/settings", { ask_who: e.target.checked }), e.target.checked ? "Names turned on" : "Names turned off");
  $("#btnNewParty").onclick = async () => {
    const g = names().length;
    if (!(await ask({ title: "Start a new party?", text: `Clears all ${g} guest name${g === 1 ? "" : "s"} from every screen. Drinks, stations and the menu stay as they are.`, ok: "Clear the names" }))) return;
    act(() => api("DELETE", "/api/guests"), "Names cleared. Ready for a new party!");
  };
  // ---------- party card: what's on tonight, plan one, end one ----------
  function renderParty() {
    const el = $("#partyCard"); if (!el || !state) return;
    const th = state.theme;
    const loaded = STATIONS.filter((s) => state.stations[s]?.ingredient).length;
    const guests = (state.settings?.guests || []).length;
    const on = !!(state.drinks.length || loaded || guests);
    const bits = [`${state.drinks.length} drink${state.drinks.length === 1 ? "" : "s"} on the menu`, `${loaded} of 6 stations filled`];
    if (guests) bits.push(`${guests} guest name${guests === 1 ? "" : "s"}`);
    el.classList.toggle("hidden", !on);
    if (!on) return;
    el.style.setProperty("--c", th?.color || "var(--sun)");
    el.innerHTML = `<span class="pc-dot"></span><p><b>Tonight: ${esc(th?.name || "your own mix")}</b> · ${bits.join(" · ")}</p>
      <button type="button" class="btn danger-quiet small" data-party="end">End the party</button>`;
  }
  async function endParty() {
    const loaded = STATIONS.filter((s) => state.stations[s]?.ingredient);
    const guests = (state.settings?.guests || []).length;
    if (!(await ask({ title: "End the party?", danger: true, ok: "End the party",
      text: `Every drink comes off the menu, all six stations are marked empty${loaded.length ? ` (${loaded.length} have something in them)` : ""}${guests ? ` and ${guests} guest name${guests === 1 ? " is" : "s are"} cleared` : ""}. Your recipes and themes are kept. Afterwards you'll drain and clean the stations at the machine.` }))) return;
    const r = await act(() => api("POST", "/api/unload", { clear_menu: true, clear_guests: true }), "Party's over. Thanks for coming!");
    if (!r) return;
    page = 0;
    const was = Object.entries(r.was);
    $("#unloadTodo").innerHTML = was.length ? `<h3>Now drain them at the machine</h3>
      <p class="sub">Put a big jug on the tray, tap <b>Drain</b>, and tap <b>Emergency stop</b> in Maintenance once only air comes out. Then <button type="button" class="linkish" data-help="h-clean">clean each station</button>.</p>
      <ol class="todo">${was.map(([s, ing]) => `<li><b>Station ${s}</b> had ${esc(ing)} <button type="button" class="btn quiet small" data-drain="${s}">Drain ${s}</button></li>`).join("")}</ol>`
      : `<h3>All clear</h3><p class="sub">Nothing was loaded, so there's nothing to drain.</p>`;
    $("#unloadTodo").classList.remove("hidden");
    show("bottles");
  }
  $("#partyCard").addEventListener("click", (e) => {
    const a = e.target.closest("[data-party]")?.dataset.party;
    if (a === "end") endParty();
  });
  $("#btnClearMenu").onclick = async () => {
    if (!(await ask({ title: "Clear the whole menu?", text: "Every drink comes off the main screen. Built-in drinks can be added back from the library, and your own recipes are kept under Your recipes.", ok: "Clear the menu", danger: true }))) return;
    act(async () => { const r = await api("POST", "/api/menu/clear"); page = 0; return r; }, "Menu cleared");
  };
  $("#btnThemes").onclick = async () => { show("bottles"); setTimeout(() => $("#planner").scrollIntoView({ behavior: "smooth" }), 30); };
  setUnit(unit);

  $$(".origin-url").forEach((el) => (el.textContent = location.origin + (el.dataset.suffix || "")));

  // ---------- API keys (admin, PIN session) ----------
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "never");
  async function loadKeys() {
    let keys;
    try { keys = await api("GET", "/api/keys"); } catch { return; }
    $("#keyList").innerHTML = keys.length ? keys.map((k) => `<div class="key-row"><div><b>${esc(k.name)}</b> <code>${esc(k.hint)}</code><span>Created ${when(k.created)} · last used ${when(k.last_used)}</span></div>
      <button type="button" class="btn danger-quiet small" data-revoke="${esc(k.id)}" data-name="${esc(k.name)}">Revoke</button></div>`).join("")
      : `<p class="sub">No keys yet.</p>`;
  }
  $("#keyForm").onsubmit = async (e) => {
    e.preventDefault();
    const r = await act(() => api("POST", "/api/keys", { name: $("#keyName").value.trim() }));
    if (!r) return;
    $("#keyName").value = "";
    $("#newKey").innerHTML = `<b>Key for ${esc(r.name)}. Copy it now: it won't be shown again.</b>
      <div class="row-end"><input id="newKeyText" class="mono grow" readonly value="${esc(r.token)}"><button type="button" class="btn go small" id="copyKey">Copy</button></div>`;
    $("#newKey").classList.remove("hidden");
    loadKeys();
  };
  $("#newKey").addEventListener("click", async (e) => {
    if (e.target.id !== "copyKey") return;
    const inp = $("#newKeyText");
    try { await navigator.clipboard.writeText(inp.value); toast("Copied"); }
    catch { inp.select(); document.execCommand("copy"); toast("Copied"); }
  });

  // show this server's real address in the kiosk instructions
  $$("#kioskUrl").forEach((el) => (el.textContent = `${location.origin}/?kiosk=1`));

  // deep links: /#help, /#mix, /#help/h-clean
  const [hv, hs] = location.hash.slice(1).split("/");
  if (["drinks", "mix", "help"].includes(hv)) { show(hv); if (hs) setTimeout(() => document.getElementById(hs)?.scrollIntoView(), 50); }

  connect();
}
