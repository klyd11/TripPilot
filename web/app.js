(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let lang = localStorage.getItem("lang") === "ar" ? "ar" : "en";
  let snap = null, acting = false;
  const t = (k, v) => {
    let s = (I18N[lang] && I18N[lang][k]) || I18N.en[k] || k;
    for (const [a, b] of Object.entries(v || {})) s = s.replace("{" + a + "}", () => /[\u0600-\u06FF]/.test(b) ? b : "\u2068" + b + "\u2069"); // isolated, so numbers keep their order in Arabic
    return s;
  };
  const PASTE = "Gulf Horizon Air: Flight GH 211 Riyadh to Dubai on 7 Dec 2026 at 18:40 has been CANCELLED.";

  // ---------- helpers (all text goes through textContent; nothing from the server is injected as HTML)
  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null) continue;
      if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v);
    }
    for (const kid of kids.flat(3)) if (kid != null && kid !== false) e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    return e;
  }
  const num = (s) => el("span", { class: /[\u0600-\u06FF]/.test(s) ? null : "num", text: s });
  const PATHS = { ok: "M5 12.5l4.5 4.5L19 7.5", failed: "M6 6l12 12M18 6L6 18", blocked: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12h6" };
  function icon(name) {
    const NS = "http://www.w3.org/2000/svg", s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
    for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) s.setAttribute(k, v);
    p.setAttribute("d", PATHS[name] || PATHS.failed); s.append(p); return s;
  }
  const inline = (text) => text.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((p) => /^\*\*[^*]+\*\*$/.test(p) ? el("strong", { text: p.slice(2, -2) }) : p.replace(/`/g, ""));
  function markdown(text) {
    const box = document.createDocumentFragment();
    let ul = null;
    for (const raw of String(text).split("\n")) {
      let line = raw.trim();
      if (/^[|\s:-]*$/.test(line)) { if (!line) ul = null; continue; }
      if (/^\|.*\|$/.test(line)) line = "- " + line.slice(1, -1).split("|").map((c) => c.trim()).filter(Boolean).join(" · ");
      const m = line.match(/^[-*•]\s+(.*)$/);
      if (m) { if (!ul) { ul = el("ul", { dir: "auto" }); box.append(ul); } ul.append(el("li", {}, inline(m[1]))); continue; }
      ul = null;
      const h = line.match(/^#+\s*(.*)$/);
      box.append(el("p", { dir: "auto" }, h ? el("strong", { text: h[1].replace(/\*\*/g, "") }) : inline(line)));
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
    if (!r.ok) throw new Error(r.status === 409 ? t("err_busy") : (typeof j.detail === "string" ? j.detail : t("err_generic")));
    return j;
  }
  const loc = () => (lang === "ar" ? "ar-AE-u-nu-latn" : "en-GB");
  const fmtClock = (iso) => { try { return new Intl.DateTimeFormat(loc(), { timeZone: "Asia/Riyadh", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(iso)); } catch { return iso; } };
  const day = (d, o) => { try { return new Intl.DateTimeFormat(loc(), { timeZone: "UTC", ...(o || { weekday: "short", day: "numeric", month: "short" }) }).format(new Date(d.slice(0, 10) + "T12:00:00Z")); } catch { return d; } };
  const hhmm = (iso) => iso.slice(11, 16);
  const dur = (s) => lang === "ar" ? String(s).replace(/(\d+)\s*h\s*(\d+)\s*min/, (_, h, m) => `${h} س ${+m} د`).replace("before the meeting", "قبل الاجتماع") : String(s);
  const money = (m) => m.currency + "\u00A0" + Number(m.amount).toLocaleString("en-US", { minimumFractionDigits: Number.isInteger(+m.amount) ? 0 : 2, maximumFractionDigits: 2 });
  const isActive = (b) => b.status === "HELD" || b.status === "CONFIRMED";
  const lost = (f) => f.status === "REBOOKED" || f.status === "AIRLINE_CANCELLED" || (f.airline_cancelled && !isActive(f));
  // Re-render a panel only when its data changed, so animations and focus are not disturbed by polling.
  const sigs = {};
  function changed(id, data) { const s = lang + JSON.stringify(data === undefined ? null : data); if (sigs[id] === s) return false; sigs[id] = s; return true; }

  function applyLang() {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
    document.querySelectorAll("[data-i18n]").forEach((n) => (n.textContent = t(n.dataset.i18n)));
    document.querySelectorAll("[data-i18n-ph]").forEach((n) => n.setAttribute("placeholder", t(n.dataset.i18nPh)));
    document.querySelectorAll("[data-i18n-aria]").forEach((n) => n.setAttribute("aria-label", t(n.dataset.i18nAria)));
    $("lang").textContent = lang === "ar" ? "English" : "العربية";
    $("lang").lang = lang === "ar" ? "en" : "ar";
    document.title = t("app");
    buildDays(); buildStyle(); relabelSteps();
  }

  // ---------- the meeting line. Monday and Tuesday are drawn wider because the decision happens there.
  const DAYS = [["2026-12-07", 27], ["2026-12-08", 37], ["2026-12-09", 12], ["2026-12-10", 12], ["2026-12-11", 12]];
  const T0 = Date.parse("2026-12-07T00:00:00+04:00"), DAY = 864e5, MEET = Date.parse("2026-12-08T14:00:00+04:00");
  function pos(ms) {
    const d = (ms - T0) / DAY;
    if (d <= 0) return 0;
    if (d >= 5) return 100;
    let acc = 0;
    for (let i = 0; i < Math.floor(d); i++) acc += DAYS[i][1];
    return acc + (d % 1) * DAYS[Math.floor(d)][1];
  }
  const dubai = (d, hm) => Date.parse(`${d}T${hm}:00+04:00`);
  function buildDays() {
    $("tl-days").replaceChildren(...DAYS.map(([d], i) => { const s = el("span", { text: day(d) }); s.style.insetInlineStart = pos(T0 + i * DAY) + "%"; return s; }));
    document.querySelectorAll(".daysep").forEach((n) => n.remove());
    for (let i = 1; i < 5; i++) { const s = el("div", { class: "daysep" }); s.style.insetInlineStart = pos(T0 + i * DAY) + "%"; $("tl-body").prepend(s); }
    $("meet").style.insetInlineStart = pos(MEET) + "%";
    $("meet-time").textContent = day("2026-12-08", { weekday: "long" }) + " 14:00";
  }
  const blocks = new Map();
  // Blocks are keyed, so a status change animates the same element instead of redrawing it.
  function place(key, cls, style, kids, live) {
    live.add(key);
    let b = blocks.get(key);
    if (!b) { b = el("div"); blocks.set(key, b); $("tl-body").append(b); }
    const s = cls + JSON.stringify(style) + kids.map((k) => k.textContent).join("|");
    if (b.dataset.s === s) return;
    b.dataset.s = s; b.className = cls; b.replaceChildren(...kids);
    b.style.insetInlineStart = b.style.insetInlineEnd = b.style.width = "";
    Object.assign(b.style, style);
  }
  function flightBlock(key, cls, f, tag, live) {
    // The block ends where the flight lands, so it can be compared with the meeting line.
    const end = pos(Date.parse(f.arrive_at));
    place(key, "blk flight " + cls, { insetInlineEnd: cls === "f-late" && Date.parse(f.arrive_at) > MEET ? `min(${100 - end}%, calc(${100 - pos(MEET)}% - 190px))` : Math.max(0.3, 100 - end) + "%" }, // too late: never drawn across the meeting line
      [el("b", {}, num(f.flight_number)), el("span", {}, num(hhmm(f.depart_at) + " - " + hhmm(f.arrive_at))), el("span", { class: "tag", text: tag })], live);
  }
  function renderTimeline() {
    const tr = snap.trip, live = new Set(), st = tr && tr.status;
    if (tr && st !== "Cancelled") {
      tr.flights.forEach((f) => {
        if (lost(f)) return flightBlock(f.booking_id, "f-cancel", f, t("cancelled"), live);
        if (!isActive(f)) return;
        const rebooked = !!f.rebooked_from;
        flightBlock(f.booking_id, f.status === "HELD" ? "f-held" : rebooked ? "f-saved" : "f-conf", f, rebooked && tr.meeting_check ? t("to_spare", { d: dur(tr.meeting_check.time_before_meeting) }) : t(f.leg), live);
      });
      if (st === "Disrupted") (snap.rescue_options || []).forEach((o) =>
        flightBlock("opt-" + o.flight_number + o.date, o.makes_meeting ? "f-ok" : "f-late", o, o.makes_meeting ? t("to_spare", { d: dur(o.time_before_meeting) }) : t("too_late"), live));
      const out = tr.flights.find((f) => f.leg === "outbound" && isActive(f));
      if (out && tr.meeting_check && tr.meeting_check.makes_meeting) {
        const a = pos(Date.parse(out.arrive_at)), b = pos(MEET);
        place("gap", "gap" + (st === "Rescued" ? " saved" : ""), { insetInlineStart: a + "%", width: Math.max(0, b - a) + "%" }, [el("span", { text: dur(tr.meeting_check.time_before_meeting) })], live);
      }
      const h = tr.hotel;
      if (h && isActive(h)) {
        const a = pos(dubai(h.check_in, "15:00")), b = pos(dubai(h.check_out, "12:00"));
        place("hotel", "blk hotel-b" + (h.status === "HELD" ? " b-held" : ""), { insetInlineStart: a + "%", width: b - a + "%" }, [el("span", { text: "\u2068" + h.name + "\u2069 · " + h.nights + " " + t("nights") })], live);
      }
    }
    const vs = (snap.visits && snap.visits.visits) || [], g = {};
    vs.forEach((v) => { const k = v.date + (v.date === "2026-12-08" && v.start >= "14:00" ? "b" : "a"); (g[k] = g[k] || []).push(v); });
    for (const [k, list] of Object.entries(g)) {
      const a = pos(dubai(list[0].date, list.map((v) => v.start).sort()[0])), b = pos(dubai(list[0].date, list.map((v) => v.end).sort().pop()));
      const before = k === "2026-12-08a"; // keep the block on its own side of the meeting line
      place("v" + k, "blk visit-b", before ? { insetInlineEnd: 100 - b + "%", width: b - a + "%" } : { insetInlineStart: a + "%", width: b - a + "%" },
        [el("span", { text: list.length === 1 ? t("visit_1") : t("visits_n", { n: list.length }) })], live);
    }
    $("tl-body").classList.toggle("with-visits", vs.length > 0);
    for (const [k, b] of blocks) if (!live.has(k)) { b.remove(); blocks.delete(k); }
    // On a phone, start the timeline at the first flight that still counts.
    const sc = $("tl-scroll"), first = document.querySelector(".blk.f-ok,.blk.f-saved") || document.querySelector(".blk.f-held,.blk.f-conf");
    if (scrollTl && sc.scrollWidth > sc.clientWidth) {
      const w = $("tl-body").offsetWidth, x = !first ? w * 0.3 : lang === "ar" ? w - first.offsetLeft - first.offsetWidth : first.offsetLeft;
      sc.scrollLeft = (lang === "ar" ? -1 : 1) * Math.max(0, x - 12);
    }
    scrollTl = false;
  }
  let heroWas = null, scrollTl = true;
  function renderHero() {
    const tr = snap.trip, st = tr && tr.status, mc = tr && tr.meeting_check, hit = tr && tr.flights.find(lost);
    let cls, title, sub, spare = mc && mc.makes_meeting ? mc.time_before_meeting : null;
    if (!tr || (st === "Cancelled" && snap.busy)) { spare = null; [cls, title, sub] = snap.busy ? ["h-none", t("h_plan"), t("h_plan_s")] : ["h-none", t("h_none"), t("h_none_s")]; }
    else if (st === "Held") [cls, title, sub] = ["h-held", t("h_held"), t("h_held_s")];
    else if (st === "Disrupted") [cls, title, sub, spare] = ["h-risk", t("h_risk"), t(snap.pending ? "h_risk_p" : "h_risk_s", { f: hit ? hit.flight_number : "" }), null];
    else if (st === "Cancelled") [cls, title, sub, spare] = ["h-none", t("h_cancel"), t("h_cancel_s"), null];
    else if (mc && !mc.makes_meeting) [cls, title, sub] = ["h-risk", t("h_late"), ""];
    else if (st === "Rescued") { const n = tr.flights.find((f) => f.rebooked_from); [cls, title, sub] = ["h-saved", t("h_saved"), t("h_saved_s", { f: n ? n.flight_number : "" })]; }
    else [cls, title, sub] = ["h-good", t("h_good"), t("h_good_s")];
    $("hero").className = "hero " + cls;
    if ($("hero-title").textContent !== title) $("hero-title").textContent = title;
    if ($("hero-sub").textContent !== sub) $("hero-sub").textContent = sub;
    $("hero-num").hidden = !spare; if (spare) $("hero-num-v").textContent = dur(spare);
    if ((st || "") !== heroWas) {
      if (heroWas !== null && (st === "Disrupted" || st === "Rescued")) $("hero").scrollIntoView({ block: "start" });
      heroWas = st || "";
      scrollTl = true;
    }
  }

  // ---------- panels
  function renderChat() {
    const items = snap.transcript;
    if (!changed("chat", [items.length, snap.busy, items.length && items[items.length - 1].text])) return;
    const box = $("chat"); box.replaceChildren(); box.classList.toggle("is-empty", !items.length);
    if (!items.length) box.append(el("p", { class: "chat-empty", text: t("chat_empty") }));
    items.forEach((m) => {
      const who = m.role === "user" ? t("you") : m.role === "assistant" ? t("agent") : t("system");
      box.append(el("div", { class: "msg " + m.role }, el("span", { class: "who", text: who }), m.role === "assistant" ? markdown(m.text) : el("p", { dir: "auto", text: m.text })));
    });
    if (snap.busy) box.append(el("p", { class: "working", text: t("working") }));
    const last = box.lastElementChild;
    // A long answer is shown from its first line, not its last.
    if (!snap.busy && last && last.offsetHeight > box.clientHeight) box.scrollTop += last.getBoundingClientRect().top - box.getBoundingClientRect().top;
    else box.scrollTop = box.scrollHeight;
  }
  function planB() {
    const p = snap.backup_plan;
    if (!p) return null;
    const b = (p.backups || [])[0], a = p.alternative;
    return el("div", { class: "planb" }, el("strong", { text: t("planb") + ": " }),
      b ? t("planb_txt", { f: p.flight_number, b: `${b.flight_number} (${day(b.date)})`, d: dur(b.time_before_meeting) }) : t("planb_none", { f: p.flight_number }),
      " " + t("planb_n", { n: p.backup_count }), a && a.price_difference ? " " + t("planb_alt", { f: `${a.flight_number} (${day(a.date)})`, n: a.backup_count, p: money(a.price_difference) }) : null);
  }
  function renderTrip() {
    const tr = snap.trip;
    if (!changed("trip", [tr, snap.backup_plan, snap.traveler && snap.traveler.name])) return;
    const c = $("trip"); c.className = "card pass p-" + (tr ? tr.status : "none");
    const head = el("div", { class: "pass-h" }, el("h2", { id: "trip-h", text: t("trip") + (tr && snap.traveler && snap.traveler.name ? " · " + snap.traveler.name : "") }), el("span", { class: "st", text: t(tr ? tr.status : "Planning") }));
    if (!tr) { c.replaceChildren(head, el("div", { class: "pass-b" }, el("p", { class: "muted", text: t("no_trip") }))); return; }
    const pick = (leg) => tr.flights.find((f) => f.leg === leg && isActive(f)) || tr.flights.find((f) => f.leg === leg && f.status !== "RELEASED") || tr.flights.find((f) => f.leg === leg);
    const o = pick("outbound"), r = pick("return"), h = tr.hotel;
    const body = el("div", { class: "pass-b" });
    if (o) body.append(el("div", { class: "route" + (lost(o) ? " struck" : "") },
      el("div", {}, el("strong", { text: o.origin }), el("span", { class: "t" }, num(hhmm(o.depart_at)))),
      el("div", { class: "mid" }, el("b", {}, num(o.flight_number)), el("i"), el("span", { text: lost(o) ? t("cancelled_by_airline") : day(o.date) })),
      el("div", { class: "end" }, el("strong", { text: o.destination }), el("span", { class: "t" }, num(hhmm(o.arrive_at))))));
    const pair = (k, ...v) => el("div", {}, el("dt", { text: t(k) }), v);
    body.append(el("dl", { class: "facts" },
      r ? pair("return", el("dd", {}, num(r.flight_number), " · " + day(r.date) + " · ", num(hhmm(r.depart_at) + " - " + hhmm(r.arrive_at)))) : null,
      h ? pair("hotel", el("dd", {}, h.name, el("br"), day(h.check_in) + " - " + day(h.check_out))) : null,
      pair("total", el("dd", { class: "big" }, num(money(tr.totals.indicative_total))), el("dd", { class: "muted" }, `(${t("indicative")}) `, num(tr.totals.text))),
      tr.hotel_free_cancel_until ? pair("free_cancel", el("dd", { text: day(tr.hotel_free_cancel_until) })) : null));
    const pb = tr.status === "Held" || tr.status === "Confirmed" ? planB() : null;
    if (pb) body.append(pb);
    if (tr.refund_terms.length) body.append(el("details", {}, el("summary", { text: t("refund_terms") }), el("ul", {}, tr.refund_terms.map((x) => el("li", { dir: "auto", text: x })))));
    body.append(el("p", { class: "muted" }, num(tr.trip_id), " · " + t("simulated")));
    c.replaceChildren(head, body);
  }
  const LABEL = { free_cancel_until: "free_cancel", time_before_meeting: "time_label" };
  function renderApproval() {
    const a = $("approval"), p = snap.pending;
    if (!p) { a.hidden = true; sigs.approval = null; a.replaceChildren(); return; }
    const isNew = a.hidden;
    if (changed("approval", [p.pending_id, snap.backup_plan])) {
      const dl = el("dl");
      p.card.lines.forEach((ln) => {
        if (ln.value == null || (Array.isArray(ln.value) && !ln.value.length)) return;
        const one = (v) => num(dur(String(v).replace(/(\d{4}-\d\d-\d\d)T(\d\d:\d\d)\S*/, "$1 $2")));
        dl.append(el("div", {}, el("dt", { text: t(LABEL[ln.key] || ln.key) }), el("dd", { class: ln.key === "total" ? "total" : null }, Array.isArray(ln.value) ? el("ul", {}, ln.value.map((v) => el("li", {}, one(v)))) : one(ln.value))));
      });
      const yes = { confirm_trip: "yes", rebook: "yes_rebook", cancel_booking: "yes_refund", cancel_trip: "yes_cancel", cancel_booking_kit: "yes_cancel" }[p.action] || "yes";
      const bY = el("button", { type: "button", class: "yes", id: "btn-yes", text: t(yes) }), bN = el("button", { type: "button", class: "no", id: "btn-no", text: t("no") });
      bY.onclick = () => act(() => api("/api/approve", { pending_id: p.pending_id, lang }));
      bN.onclick = () => act(() => api("/api/reject", { lang }));
      a.replaceChildren(el("h2", { id: "approval-h", text: t("approval_title") + ": " + t(p.card.title_key) }), dl, ...[p.action === "confirm_trip" ? planB() : null].filter(Boolean), el("div", { class: "acts" }, bY, bN));
    }
    a.hidden = false;
    $("btn-yes").disabled = $("btn-no").disabled = snap.busy || acting;
    if (isNew) { const r = a.getBoundingClientRect(); if (r.bottom > innerHeight || r.top < 0) a.scrollIntoView({ block: "nearest" }); }
  }
  function renderPlans() {
    const c = $("plans"), p = snap.plans, show = p && p.plans && p.plans.length && (!snap.trip || snap.trip.status === "Cancelled");
    c.hidden = !show; if (!show) { sigs.plans = null; return; }
    if (changed("plans", p)) c.replaceChildren(el("h2", { id: "plans-h", text: t("plans_title") + (p.budget ? " · " + t("budget") + " " + Number(p.budget.amount).toLocaleString("en-US") : "") }),
      el("div", { class: "plans" }, p.plans.map((x) => {
        const label = I18N[lang]["p_" + String(x.name).toLowerCase()] || x.name;
        const b = el("button", { type: "button", class: x.recommended ? "pick" : "pick secondary", text: t("choose", { n: label }) });
        b.onclick = () => act(() => api("/api/chat", { message: lang === "ar" ? `أختار خطة ${label} (${x.name})` : `I choose the ${x.name} plan`, lang }));
        return el("article", { class: "plan" + (x.recommended ? " rec" : "") }, x.recommended ? el("span", { class: "rec-tag", text: t("recommended") }) : null, el("h3", { text: label }),
          el("div", { class: "price" }, num(money(x.total))), el("p", { class: "muted", text: t("indicative") }),
          el("p", {}, num(x.outbound), x.outbound_date ? " · " + day(x.outbound_date) : "", el("br"), x.hotel),
          el("p", { class: x.within_budget ? "yes-b" : "no-b", text: t(x.within_budget ? "in_budget" : "over_budget") }),
          el("p", { class: x.within_policy ? "yes-b" : "no-b", text: t(x.within_policy ? "in_policy" : "out_policy") }),
          el("p", { text: t(x.refundable ? "refundable" : "non_refundable") }), x.backup_count != null ? el("p", {}, t("backups") + ": ", num(x.backup_count)) : null,
          x.trade_off ? el("p", { class: "muted", dir: "auto", text: x.trade_off }) : null, b);
      })));
    c.querySelectorAll("button").forEach((b) => (b.disabled = snap.busy || acting));
  }
  function renderRescue() {
    const c = $("rescue"), s = snap.rescue_summary;
    c.hidden = !s; if (!s) { sigs.rescue = null; return; }
    if (!changed("rescue", [s, snap.rescue_seconds])) return;
    const u = s.hotel_unrecoverable;
    const side = (k, x) => el("div", { class: k }, t(k), el("b", {}, num(x.flight)), el("p", {}, t("arrival") + ": " + day(x.arrival) + " ", num(hhmm(x.arrival))), el("p", { text: k === "before" ? t("cancelled_by_airline") : dur(x.time_before_meeting) + " " + t("time_before") }));
    c.replaceChildren(el("h2", { id: "rescue-h", text: t("rescue_title") }), el("div", { class: "ba" }, side("before", s.before), side("after", s.after)),
      el("dl", { class: "rs" }, el("div", {}, el("dt", { text: t("extra_cost") }), el("dd", {}, num(money(s.extra_flight_cost)))),
        u ? el("div", {}, el("dt", { text: t("unrecoverable") }), el("dd", {}, num(money(u)), " ", el("small", { text: t("night_n", { n: u.nights }) }))) : null,
        snap.rescue_seconds != null ? el("div", {}, el("dt", { text: t("rescue_time") }), el("dd", {}, num(snap.rescue_seconds), " " + t("seconds"))) : null));
  }
  function renderVisits() {
    const c = $("visits"), v = snap.visits, show = v && v.visits && v.visits.length;
    c.hidden = !show; if (!show) { sigs.visits = null; return; }
    if (!changed("visits", v)) return;
    const when = (x) => x == null ? "-" : typeof x === "string" ? x.replace("T", " ").slice(0, 16) : `${x.date || ""} ${x.start || ""}`.trim();
    c.replaceChildren(el("h2", { id: "visits-h" }, t("visits_title") + " ", el("span", { class: "tagline", text: t("sample_data") })),
      ...((v.moved || []).length ? [el("div", { class: "moved" }, el("strong", { text: t("moved") }), v.moved.map((m) => el("div", {}, m.name + ": ", num(when(m.from)), lang === "ar" ? " ← " : " → ", num(when(m.to)))))] : []),
      el("ul", { class: "vlist" }, v.visits.map((x) => el("li", {}, el("div", {}, day(x.date), el("br"), num(x.start + " - " + x.end)),
        el("div", {}, el("strong", { text: x.name }), " · " + t("hall") + " " + String(x.hall).replace(/^hall\s*/i, ""), el("br"), el("span", { class: "muted", dir: "auto", text: x.reason || (x.topics || []).join(", ") }))))));
  }
  function renderDrafts() {
    const c = $("drafts"), d = snap.drafts;
    c.hidden = !d; if (!d) { sigs.drafts = null; return; }
    if (!changed("drafts", d)) return;
    const one = (k) => {
      const text = d[k] && (d[k][lang] || d[k].en);
      if (!text) return null;
      const b = el("button", { type: "button", class: "chip", text: t("copy") });
      b.onclick = async () => { try { await navigator.clipboard.writeText(text); b.textContent = t("copied"); } catch { toast(t("err_generic")); } };
      return el("div", { class: "draft" }, el("h3", { text: t(k) }), el("p", { dir: "auto", text }), b);
    };
    c.replaceChildren(el("h2", { id: "drafts-h" }, t("drafts_title") + " ", el("span", { class: "tagline", text: t("draft_tag") })), ...["host", "manager"].map(one).filter(Boolean));
  }
  function renderDayPlan() {
    const c = $("dayplan"), p = snap.day_plan;
    c.hidden = !p; if (!p) { sigs.day = null; return; }
    if (changed("day", p)) c.replaceChildren(el("details", {}, el("summary", { text: t("day_plan") }), el("ul", { class: "vlist" }, p.days.map((d) => el("li", {}, el("strong", { text: day(d.date) }), el("div", {}, d.items.map((i) => el("div", { dir: "auto" }, i.time ? num(i.time) : null, " " + i.text))))))));
  }

  // ---------- agent activity: one group for planning, one for the rescue, kept across runs
  const groups = { plan: null, rescue: null }, runs = new Map();
  let cur = null, scanRun = null;
  function group(k) {
    if (!groups[k]) {
      groups[k] = el("div", { class: "grp" }, el("h3", { "data-g": "g_" + k, text: t("g_" + k) }), el("p", { class: "sum" }), el("div", { class: "runs" }));
      $("steps").append(groups[k]);
    }
    return groups[k];
  }
  function stepRow(e) {
    const title = (I18N[lang].s || {})[e.tool] || I18N.en.s[e.tool] || String(e.tool).replace(/_/g, " ");
    const tm = e.time ? new Date(e.time) : null, ok = e.status === "ok", word = t("step_" + (ok ? "ok" : e.status === "blocked" ? "blocked" : "failed"));
    return el("div", { class: "step " + e.status }, icon(e.status), el("b", {}, title, ok ? null : " (" + word + ")"), el("span", { class: "tm num", text: tm && !isNaN(tm) ? tm.toTimeString().slice(0, 8) : "" }),
      e.summary ? el("p", { dir: "auto", text: e.summary }) : null);
  }
  function relabelSteps() {
    document.querySelectorAll("[data-g]").forEach((n) => (n.textContent = t(n.dataset.g)));
    for (const r of runs.values()) r.node.replaceChildren(...r.events.map(stepRow));
    sums();
  }
  function sums() {
    for (const k of ["plan", "rescue"]) {
      if (!groups[k]) continue;
      const rs = [...runs.values()].filter((r) => r.phase === k && r.events.length), n = rs.reduce((a, r) => a + r.events.length, 0);
      const done = rs.every((r) => r.secs != null), s = Math.round(rs.reduce((a, r) => a + (r.secs || 0), 0) * 10) / 10;
      groups[k].querySelector(".sum").textContent = done ? t("sum", { n, s }) : t("sum_n", { n });
      groups[k].hidden = !n;
    }
  }
  function setPhase(r, k) { if (r.phase !== k) { r.phase = k; group(k).querySelector(".runs").append(r.node); } }
  async function pull(r) {
    const j = await api(`/api/runs/${encodeURIComponent(r.id)}?after=${r.seq}`);
    const box = $("steps"), stick = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
    (j.events || []).forEach((e) => {
      if (e.sequence <= r.seq) return;
      r.seq = e.sequence; r.events.push(e); r.node.append(stepRow(e));
      if (e.tool === "read_airline_message" && scanRun === r.id) $("scan-result").textContent = e.summary;
      if (e.status === "ok" && (e.tool === "simulate_airline_cancellation" || e.tool === "read_airline_message")) setPhase(r, "rescue");
    });
    if (j.kind === "rescue") setPhase(r, "rescue");
    if (j.status === "done" || j.status === "error") {
      r.secs = j.duration_s == null ? 0 : j.duration_s;
      if (scanRun === r.id && !r.events.some((e) => e.tool === "read_airline_message")) $("scan-result").textContent = "";
    }
    if ((j.events || []).length && stick) box.scrollTop = box.scrollHeight;
  }
  async function pollSteps() {
    const run = snap.last_run;
    if (!run) {
      if (runs.size) { runs.clear(); $("steps").replaceChildren(); groups.plan = groups.rescue = cur = null; }
      $("steps-empty").hidden = false; return;
    }
    if (cur && cur.id !== run.run_id && cur.secs == null) await pull(cur);
    let r = runs.get(run.run_id);
    if (!r) {
      r = { id: run.run_id, seq: 0, events: [], node: el("div"), phase: null, secs: null };
      runs.set(r.id, r); setPhase(r, run.kind === "rescue" || (snap.trip && ["Disrupted", "Rescued"].includes(snap.trip.status)) ? "rescue" : "plan");
    }
    cur = r;
    if (r.secs == null) await pull(r);
    const running = run.status === "running";
    let w = $("steps").querySelector(".working");
    if (running) { if (!w) w = el("p", { class: "working" }); w.textContent = t("working"); if ($("steps").lastElementChild !== w) $("steps").append(w); } else if (w) w.remove();
    $("steps-empty").hidden = running || [...runs.values()].some((x) => x.events.length);
    sums();
  }

  // ---------- travel style
  const TOPICS = { AI: "الذكاء الاصطناعي", cybersecurity: "الأمن السيبراني", fintech: "التقنية المالية", health: "الصحة", cloud: "الحوسبة السحابية", robotics: "الروبوتات" };
  const style = { pace: "relaxed", interests: ["AI", "fintech"] };
  function buildStyle() {
    const fill = (box, keys, label, on, pick) => box.replaceChildren(...keys.map((k) => {
      const b = el("button", { type: "button", class: "chip", "aria-pressed": String(on(k)), "data-k": k, text: label(k) });
      b.onclick = () => { pick(k); buildStyle(); const again = box.querySelector(`[data-k="${k}"]`); if (again) again.focus(); };
      return b;
    }));
    fill($("paces"), ["relaxed", "balanced", "packed"], (k) => t(k), (k) => style.pace === k, (k) => (style.pace = k));
    fill($("interests"), Object.keys(TOPICS), (k) => lang === "ar" ? TOPICS[k] : k[0].toUpperCase() + k.slice(1), (k) => style.interests.includes(k), (k) => {
      if (style.interests.includes(k)) style.interests = style.interests.filter((x) => x !== k); else if (style.interests.length < 3) style.interests.push(k);
    });
  }
  function styleSentence(ar) {
    const b = Math.max(1, Math.round(+$("budget").value || 4500)).toLocaleString("en-US"), i = style.interests;
    if (ar) return `أسلوب سفري: وتيرة ${I18N.ar[style.pace]} (${style.pace})` + (i.length ? `، واهتماماتي ${i.map((k) => `${TOPICS[k]} (${k})`).join(" و")}` : "") + `، وميزانية الرحلة ${b} ريال سعودي (SAR ${b}).`;
    return `My travel style: ${style.pace} pace` + (i.length ? `, interested in ${i.length > 1 ? i.slice(0, -1).join(", ") + " and " + i[i.length - 1] : i[0]}` : "") + `, trip budget SAR ${b}.`;
  }
  const firstRequest = () => snap && !snap.trip && !snap.transcript.some((m) => m.role === "user");

  // ---------- polling: one refresh at a time
  let inflight = null, fails = 0;
  function refresh() {
    if (inflight) return inflight;
    inflight = (async () => {
      try {
        snap = await api("/api/state"); fails = 0;
        $("clock").textContent = fmtClock(snap.clock);
        renderAll();
        await pollSteps();
      } catch (e) { if (++fails === 4) toast(t("err_conn")); }
      finally { inflight = null; }
    })();
    return inflight;
  }
  function renderAll() {
    if (!snap) return;
    [renderHero, renderTimeline, renderChat, renderTrip, renderPlans, renderApproval, renderRescue, renderVisits, renderDrafts, renderDayPlan].forEach((f) => { try { f(); } catch (e) { console.error(e); } });
    const lock = snap.busy || acting;
    $("style-card").hidden = !firstRequest();
    $("simulate").disabled = $("scan").disabled = $("paste").disabled = !snap.can_simulate || lock;
    $("send").disabled = $("reset").disabled = lock;
  }
  async function act(fn) {
    if (acting) return;
    acting = true; renderAll();
    try { await fn(); } catch (e) { toast(e.message); }
    if (inflight) await inflight;
    acting = false;
    await refresh();
  }

  // ---------- scan the airline notice
  let stream = null;
  function stopCam() { if (stream) stream.getTracks().forEach((x) => x.stop()); stream = null; $("cam").srcObject = null; }
  async function openScan() {
    $("shot").hidden = true; $("cam").hidden = false; $("cam-msg").textContent = ""; $("snap-btn").disabled = true; $("upload-btn").disabled = false;
    $("scan-dlg").showModal();
    try {
      const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1280 } }, audio: false });
      if (!$("scan-dlg").open || !$("shot").hidden) { s.getTracks().forEach((x) => x.stop()); return; }
      stream = s; $("cam").srcObject = s; $("snap-btn").disabled = false;
    } catch { if ($("shot").hidden) { $("cam").hidden = true; $("cam-msg").textContent = t("no_camera"); } }
  }
  async function sendPhoto(src, w, h) {
    if (!w || !h) return;
    const k = Math.min(1, 1280 / Math.max(w, h)), c = el("canvas");
    c.width = Math.round(w * k); c.height = Math.round(h * k);
    c.getContext("2d").drawImage(src, 0, 0, c.width, c.height);
    const url = c.toDataURL("image/jpeg", 0.85);
    stopCam(); $("cam").hidden = true; $("shot").src = url; $("shot").hidden = false;
    $("snap-btn").disabled = $("upload-btn").disabled = true; $("cam-msg").textContent = t("sending");
    try {
      const j = await api("/api/scan", { image_b64: url.split(",")[1], media_type: "image/jpeg", lang });
      scanRun = j.run_id; $("scan-thumb").src = url; $("scan-strip").hidden = false; $("scan-result").textContent = t("reading");
      $("scan-dlg").close(); await refresh();
    } catch (e) { $("cam-msg").textContent = e.message; $("upload-btn").disabled = false; }
  }
  $("scan").onclick = openScan;
  $("scan-close").onclick = () => $("scan-dlg").close();
  $("scan-dlg").addEventListener("close", stopCam);
  $("snap-btn").onclick = () => sendPhoto($("cam"), $("cam").videoWidth, $("cam").videoHeight);
  $("upload-btn").onclick = () => $("file").click();
  $("file").onchange = () => {
    const f = $("file").files[0];
    if (!f) return;
    const u = URL.createObjectURL(f), i = new Image();
    $("file").value = "";
    i.onload = () => { sendPhoto(i, i.naturalWidth, i.naturalHeight); URL.revokeObjectURL(u); };
    i.onerror = () => { $("cam-msg").textContent = t("bad_image"); URL.revokeObjectURL(u); };
    i.src = u;
  };

  // ---------- events
  $("form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    let v = $("chat-input").value.trim();
    if (!v || !snap || snap.busy || acting) return;
    if (firstRequest()) v += " " + styleSentence(/[\u0600-\u06FF]/.test(v));
    act(async () => { await api("/api/chat", { message: v, lang }); $("chat-input").value = ""; });
  });
  $("chat-input").addEventListener("keydown", (ev) => { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) $("form").requestSubmit(); });
  const example = (l) => async () => { try { const j = await api("/api/example?lang=" + l); $("chat-input").value = j.text; $("chat-input").focus(); } catch (e) { toast(e.message); } };
  $("example-en").onclick = example("en"); $("example-ar").onclick = example("ar");
  $("paste").onclick = () => { $("chat-input").value = PASTE; $("chat-input").focus(); };
  $("reset").onclick = () => act(async () => { await api("/api/reset", {}); $("scan-strip").hidden = true; $("scan-thumb").removeAttribute("src"); scanRun = null; });
  $("simulate").onclick = () => act(() => api("/api/simulate-cancellation", { lang }));
  $("lang").onclick = () => { lang = lang === "ar" ? "en" : "ar"; localStorage.setItem("lang", lang); applyLang(); if (snap) { $("clock").textContent = fmtClock(snap.clock); renderAll(); } };

  applyLang();
  refresh();
  setInterval(refresh, 1000);
})();
