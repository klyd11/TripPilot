(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let lang = localStorage.getItem("lang") || "en";
  let snap = null, stepsRun = null, stepsSeq = 0, lastChatLen = -1;
  const t = (k) => (I18N[lang] && I18N[lang][k]) || I18N.en[k] || k;

  // ---------- helpers (all text goes through textContent; nothing from the server is injected as HTML)
  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v);
    }
    for (const kid of kids.flat()) if (kid != null) e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    return e;
  }
  const num = (s) => el("span", { class: "num", text: s });
  function inline(text) {
    const out = [];
    text.split(/(\*\*[^*]+\*\*)/g).forEach((part) => {
      if (/^\*\*[^*]+\*\*$/.test(part)) out.push(el("strong", { text: part.slice(2, -2) })); else if (part) out.push(part);
    });
    return out;
  }
  function markdown(text) {
    const box = document.createDocumentFragment();
    let ul = null;
    for (const raw of String(text).split("\n")) {
      const line = raw.replace(/\s+$/, "");
      const m = line.match(/^\s*[-*]\s+(.*)$/);
      if (m) { if (!ul) { ul = el("ul"); box.append(ul); } ul.append(el("li", {}, inline(m[1]))); continue; }
      ul = null;
      if (line.trim()) box.append(el("p", {}, inline(line.replace(/^#+\s*/, ""))));
    }
    return box;
  }
  function toast(msg) {
    const x = $("toast"); x.textContent = msg; x.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(() => (x.hidden = true), 6000);
  }
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(r.status === 409 ? t("err_busy") : (j.detail || t("err_generic")));
    return j;
  }
  const fmtClock = (iso) => {
    try {
      return new Intl.DateTimeFormat(lang === "ar" ? "ar-SA-u-nu-latn" : "en-GB", { timeZone: "Asia/Riyadh", weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(iso)) + " (Riyadh)";
    } catch { return iso; }
  };
  const hhmm = (iso) => iso.slice(11, 16);
  const dmy = (iso) => iso.slice(0, 10);

  // ---------- static texts and direction
  function applyLang() {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
    document.querySelectorAll("[data-i18n]").forEach((n) => (n.textContent = t(n.dataset.i18n)));
    document.querySelectorAll("[data-i18n-ph]").forEach((n) => n.setAttribute("placeholder", t(n.dataset.i18nPh)));
    document.querySelectorAll("[data-i18n-aria]").forEach((n) => n.setAttribute("aria-label", t(n.dataset.i18nAria)));
    $("lang").textContent = lang === "ar" ? "English" : "العربية";
    document.title = t("app");
  }

  // ---------- render
  function renderClock() { $("clock").textContent = snap ? fmtClock(snap.clock) : "-"; }

  function renderChat() {
    const box = $("chat");
    const items = snap.transcript;
    const sig = items.length + ":" + snap.busy + lang;
    if (sig === lastChatLen) return;
    lastChatLen = sig;
    box.replaceChildren();
    items.forEach((m) => {
      const who = m.role === "user" ? t("you") : m.role === "assistant" ? t("agent") : t("system");
      box.append(el("div", { class: "msg " + m.role, dir: "auto" }, el("span", { class: "who", text: who }), m.role === "assistant" ? markdown(m.text) : el("p", { text: m.text })));
    });
    if (snap.busy) box.append(el("div", { class: "msg system working", text: t("working") }));
    box.scrollTop = box.scrollHeight;
  }

  function renderTrip() {
    const c = $("trip"); c.replaceChildren();
    c.append(el("h2", { id: "trip-h", text: t("trip") }));
    const tr = snap.trip;
    if (!tr) { c.append(el("p", { class: "muted", text: t("no_trip") }), el("span", { class: "badge s-Planning", text: t("Planning") })); return; }
    c.append(el("p", {}, el("span", { class: "muted", text: t("status") + ": " }), el("span", { class: "badge s-" + tr.status, text: t(tr.status) }), " ", el("span", { class: "muted", text: tr.trip_id }), " ", el("span", { class: "muted", text: "· " + t("simulated") })));
    const grid = el("div", { class: "trip-grid" });
    const fl = el("div", {}, el("h3", { text: t("flights") }));
    tr.flights.forEach((f) => {
      const cancelled = f.airline_cancelled && f.status !== "CONFIRMED" && f.status !== "HELD";
      if (f.status === "RELEASED" || (f.status === "REBOOKED" && false)) return;
      fl.append(el("div", { class: "flight" + (cancelled || f.status === "REBOOKED" ? " cancelled" : "") },
        num(f.flight_number), " ", f.origin, " → ", f.destination, " ", num(f.date), " ", num(hhmm(f.depart_at)), "–", num(hhmm(f.arrive_at)),
        (cancelled || f.status === "REBOOKED") ? el("span", { text: " (" + t("cancelled_by_airline") + ")" }) : null));
    });
    grid.append(fl);
    const h = tr.hotel;
    grid.append(el("div", {}, el("h3", { text: t("hotel") }), h ? el("div", {}, h.name, " ", num(h.check_in + " → " + h.check_out)) : "-"));
    grid.append(el("div", {}, el("h3", { text: t("total") }),
      el("div", { class: "big" }, num(tr.totals.text)),
      el("div", { class: "muted" }, "≈ ", num(tr.totals.indicative_total.currency + " " + tr.totals.indicative_total.amount.toFixed(2)), " (" + t("indicative") + ")")));
    const mc = tr.meeting_check;
    grid.append(el("div", {}, el("h3", { text: t("time_before") }),
      mc ? el("div", { class: "big" }, num(mc.time_before_meeting)) : "-",
      mc ? el("div", { class: "muted", text: t("meeting") }) : null));
    c.append(grid);
    if (tr.hotel_free_cancel_until) c.append(el("p", { class: "muted" }, t("free_cancel") + ": ", num(tr.hotel_free_cancel_until)));
    if (tr.status === "Held" && tr.hold_expires_at) c.append(el("p", { class: "muted" }, t("hold_expires") + ": ", num(dmy(tr.hold_expires_at) + " " + hhmm(tr.hold_expires_at))));
    if (tr.refund_terms.length) c.append(el("details", {}, el("summary", { text: t("refund_terms") }), el("ul", {}, tr.refund_terms.map((x) => el("li", { text: x })))));
  }

  const LABEL = { flights: "flights", hotel: "hotel", total: "total", refund_terms: "refund_terms", free_cancel_until: "free_cancel", hold_expires: "hold_expires", meeting: "time_before", from: "from", to: "to", time_before_meeting: "time_before_meeting", hotel_loss: "hotel_loss" };
  function renderApproval() {
    const a = $("approval"), p = snap.pending;
    if (!p) { a.hidden = true; a.replaceChildren(); return; }
    const sig = p.pending_id + lang + snap.busy;
    if (a.dataset.sig === sig) return;
    a.dataset.sig = sig; a.hidden = false; a.replaceChildren();
    const dl = el("dl");
    p.card.lines.forEach((ln) => {
      if (ln.value == null) return;
      dl.append(el("dt", { text: t(LABEL[ln.key] || ln.key) }), el("dd", {}, Array.isArray(ln.value) ? el("ul", {}, ln.value.map((v) => el("li", {}, num(v)))) : num(String(ln.value))));
    });
    const yes = { confirm_trip: "yes", rebook: "yes_rebook", cancel_booking: "yes_refund", cancel_trip: "yes_cancel", cancel_booking_kit: "yes_cancel" }[p.action] || "yes";
    const bY = el("button", { type: "button", class: "yes", id: "btn-yes", text: t(yes) });
    const bN = el("button", { type: "button", class: "no", id: "btn-no", text: t("no") });
    bY.disabled = bN.disabled = snap.busy;
    bY.onclick = () => act(() => api("/api/approve", { pending_id: p.pending_id, lang }));
    bN.onclick = () => act(() => api("/api/reject", { lang }));
    a.append(el("h3", { id: "approval-h", text: t("approval_title") + ": " + t(p.card.title_key) }), dl, el("p", { class: "muted", text: t("pending_note") }), el("div", { class: "row" }, bY, bN));
  }

  function renderRescue() {
    const c = $("rescue"), s = snap.rescue_summary;
    if (!s) { c.hidden = true; c.replaceChildren(); return; }
    c.hidden = false; c.replaceChildren();
    const b = s.before, a = s.after, u = s.hotel_unrecoverable;
    c.append(el("h2", { id: "rescue-h", text: t("rescue_title") }),
      el("table", { class: "ba" },
        el("thead", {}, el("tr", {}, el("th", {}), el("th", { text: t("before") }), el("th", { text: t("after") }))),
        el("tbody", {},
          el("tr", {}, el("th", { text: t("flights") }), el("td", {}, num(b.flight), " (" + t("cancelled_by_airline") + ")"), el("td", {}, num(a.flight))),
          el("tr", {}, el("th", { text: t("arrival") }), el("td", {}, num(b.arrival)), el("td", {}, num(a.arrival))),
          el("tr", {}, el("th", { text: t("time_before_meeting") }), el("td", {}, num(b.time_before_meeting)), el("td", {}, num(a.time_before_meeting))),
          el("tr", {}, el("th", { text: t("extra_cost") }), el("td", { colspan: "2" }, num(s.extra_flight_cost.currency + " " + s.extra_flight_cost.amount.toFixed(2)))),
          el("tr", {}, el("th", { text: t("unrecoverable") }), el("td", { colspan: "2" }, u ? num(u.currency + " " + u.amount.toFixed(2) + " (" + u.nights + ")") : "-")))));
    if (snap.rescue_seconds != null) c.append(el("p", { class: "big" }, t("agent_took") + " ", num(String(snap.rescue_seconds)), " " + t("seconds")));
  }

  function buttons() {
    $("simulate").disabled = !snap.can_simulate || snap.busy;
    $("send").disabled = snap.busy;
    $("reset").disabled = snap.busy;
  }

  async function pollSteps() {
    const run = snap.last_run;
    if (!run) { $("steps").replaceChildren(); $("steps-empty").hidden = false; stepsRun = null; stepsSeq = 0; return; }
    if (run.run_id !== stepsRun) { stepsRun = run.run_id; stepsSeq = 0; $("steps").replaceChildren(); }
    const r = await api(`/api/runs/${run.run_id}?after=${stepsSeq}`);
    r.events.forEach((e) => {
      stepsSeq = e.sequence;
      $("steps").append(el("li", {}, el("span", { class: "st st-" + e.status, text: e.status === "ok" ? "✔ " + t("step_ok") : e.status === "blocked" ? "⛔ " + t("step_blocked") : "✖ " + t("step_failed") }), el("strong", { text: e.tool }), ": ", e.summary));
    });
    $("steps-empty").hidden = $("steps").children.length > 0;
    $("steps").scrollTop = $("steps").scrollHeight;
  }

  async function refresh() {
    try {
      snap = await api("/api/state");
      renderClock(); renderChat(); renderTrip(); renderApproval(); renderRescue(); buttons();
      await pollSteps();
    } catch (e) { /* server restarting; try again next tick */ }
  }

  async function act(fn) {
    try { await fn(); } catch (e) { toast(e.message); }
    await refresh();
  }

  // ---------- events
  $("form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const v = $("chat-input").value.trim();
    if (!v) return;
    $("chat-input").value = "";
    act(() => api("/api/chat", { message: v, lang }));
  });
  $("chat-input").addEventListener("keydown", (ev) => { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) $("form").requestSubmit(); });
  $("example").onclick = async () => { const j = await api("/api/example?lang=" + lang); $("chat-input").value = j.text; $("chat-input").focus(); };
  $("reset").onclick = () => act(async () => { await api("/api/reset", {}); stepsRun = null; lastChatLen = -1; $("approval").dataset.sig = ""; });
  $("simulate").onclick = () => act(() => api("/api/simulate-cancellation", { lang }));
  $("lang").onclick = () => { lang = lang === "ar" ? "en" : "ar"; localStorage.setItem("lang", lang); applyLang(); lastChatLen = -1; if (snap) { $("approval").dataset.sig = ""; renderClock(); renderChat(); renderTrip(); renderApproval(); renderRescue(); } };

  applyLang();
  refresh();
  setInterval(refresh, 1000);
})();
