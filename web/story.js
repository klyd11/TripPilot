/* Story mode: Sam's trip in ten fixed steps. Nothing here calls the agent: the page in the frame is the real page,
   fed from story-data.js, a recording of one real run. It moves only when the presenter presses Next. */
(() => {
  const $ = (id) => document.getElementById(id), frame = $("app"), D = window.STORY;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let voiceOn = "speechSynthesis" in window, voice = null, token = 0, at = -1;

  // ---------- recorded backend for the page in the frame
  let S = D.states.empty, shown = null;  // shown: how many events of the replaying run are visible
  const json = (o, status = 200) => new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
  let onChat = null, onApprove = null;
  window.tpStory = async (path, opt) => {
    if (path === "/api/state") return json(S);
    const run = /^\/api\/runs\/([^?]+)\?after=(\d+)/.exec(path);
    if (run) {
      const r = D.runs[run[1]], replay = shown != null && S.last_run && S.last_run.run_id === run[1];
      return json({ ...r, status: replay ? "running" : "done", duration_s: replay ? null : r.duration_s,
        events: r.events.filter((e, i) => e.sequence > +run[2] && (!replay || i < shown)) });
    }
    if (path === "/api/approve" && onApprove) { const f = onApprove; onApprove = null; setTimeout(f, 150); return json({ run_id: S.last_run.run_id }); }
    if ((path === "/api/chat" || path === "/api/scan") && onChat) { const f = onChat; onChat = null; return json({ run_id: f() }); }
    return json({ detail: "This is the recorded story. Open the live demo to try it yourself." }, 409);
  };
  const doc = () => frame.contentDocument, el = (id) => doc().getElementById(id);
  const refresh = () => { const w = frame.contentWindow; return w && w.tpRefresh ? w.tpRefresh() : null; };
  const set = async (name) => { S = D.states[name]; shown = null; await refresh(); await refresh(); };
  async function replay(name, ms, t, hold) {  // the recorded steps, with the waiting time cut
    S = D.states[name + "_run"]; shown = 0;
    const n = D.runs[S.last_run.run_id].events.length;
    for (let i = 1; i <= n; i++) { await sleep(ms / n); if (t !== token) return; shown = i; refresh(); }
    if (hold) return;  // stay on the working view until Next
    await sleep(350); if (t === token) await set(name);
  }

  // ---------- frame
  function fit() {
    const w = innerWidth, h = $("stage").clientHeight, k = Math.min(1, Math.max(0.72, h / 900));
    frame.style.width = w / k + "px"; frame.style.height = h / k + "px"; frame.style.transform = `scale(${k})`;
  }
  addEventListener("resize", fit);
  const CSS = "html{scrollbar-width:none}.head-actions a{display:none!important}[data-spot]{position:relative!important;z-index:20!important;outline:5px solid #F5B83D!important;outline-offset:5px;border-radius:12px;box-shadow:0 0 0 200vmax rgba(13,29,53,.5)!important}";
  function load() {
    return new Promise((r) => {
      const keep = localStorage.getItem("lang"); localStorage.setItem("lang", "en");
      frame.onload = () => {
        keep == null ? localStorage.removeItem("lang") : localStorage.setItem("lang", keep);  // leave the live page's language alone
        const s = doc().createElement("style"); s.textContent = CSS; doc().head.append(s);
        doc().addEventListener("keydown", keys); fit(); r();
      };
      frame.src = "/?story=" + Date.now();
    });
  }
  function spot(id) {
    doc().querySelectorAll("[data-spot]").forEach((x) => x.removeAttribute("data-spot"));
    const n = id && el(id); if (!n || n.hidden) return;
    n.setAttribute("data-spot", "");
    const t = token, w = frame.contentWindow, H = w.innerHeight;
    const center = (behavior) => { const r = n.getBoundingClientRect(); w.scrollBy({ top: r.height > H - 60 ? r.top - 20 : r.top - (H - r.height) / 2, behavior }); };
    center("smooth");
    setTimeout(() => { if (t === token && n.hasAttribute("data-spot")) center("instant"); }, 750);  // a redraw can cut the smooth scroll short
  }
  const top = (now) => { spot(null); frame.contentWindow.scrollTo({ top: 0, behavior: now ? "instant" : "smooth" }); };

  // ---------- scenes
  const node = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
  function scene(o) {
    $("scene").className = "scene " + (o.mood || ""); $("stamp").textContent = o.stamp; $("title").textContent = o.title; $("lead").textContent = o.lead || "";
    $("extra").replaceChildren(...(o.extra || [])); $("dot").style.top = `calc(${o.at}% - 13px)`;
  }
  const hide = () => $("scene").classList.add("off");
  const phone = () => node("div", { className: "phone" }, node("img", { src: "/static/notice-sample.png", alt: "Gulf Horizon Air notice: flight GH 211, Riyadh to Dubai, 7 December 2026, 18:40, cancelled" }));
  const fact = (v, k) => node("div", {}, node("strong", { textContent: v }), node("span", { textContent: k }));
  const secs = (n) => D.states[n].last_run.duration_s.toFixed(1) + " s";

  // base: the recorded state each step starts from. say: the caption and the spoken line.
  const STEPS = [
    { chap: "The meeting", when: "Tue 1 Dec, 10:00", base: "empty",
      say: "I'm Sam. Next Tuesday at two, I have a meeting at GITEX in Dubai. I can't miss it.",
      scene: { stamp: "Riyadh, one week before", title: "I'm Sam. I have one meeting I can't miss.", lead: "Tuesday 8 December, 14:00, at GITEX in Dubai.", at: 4 } },
    { chap: "The ask", when: "Tue 1 Dec, 10:00", base: "empty",
      say: "I just tell TripPilot what I need. It checks my policy, the flights and the hotels.",
      run: async (t) => {
        top(true); spot("form"); const box = el("chat-input");
        for (let i = 0; i <= D.ask.length; i += 5) { if (t !== token) return; box.value = D.ask.slice(0, i + 5); await sleep(28); }
        await sleep(350); if (t !== token) return;
        onChat = () => { replay("plan", 4200, t, true); return D.states.plan.last_run.run_id; };
        spot(null); el("send").click(); await sleep(700); if (t === token) spot("steps");
      } },
    { chap: "My decision", when: "Tue 1 Dec, 10:00", base: "plan", approve: true,
      say: "It found a trip in my budget, with a Plan B. But it can't book without me. I say yes.",
      run: async () => spot("approval") },
    { chap: "Booked once", when: "Tue 1 Dec, evening", base: "book",
      say: "Booked. Later I forget, and ask again. It doesn't book twice.",
      run: async (t) => { top(); await sleep(2300); if (t !== token) return; await replay("again", 500, t); if (t !== token) return; const c = el("chat"); c.scrollTop = c.scrollHeight; spot("chat"); } },
    { chap: "The bad news", when: "Mon 7 Dec, 15:00", base: "again",
      say: "Monday. My bag is packed, and my phone buzzes. Tonight's flight is cancelled.",
      scene: () => ({ mood: "bad", stamp: "Riyadh, the day I fly", title: "Then my phone buzzes.", at: 72, extra: [phone()] }) },
    { chap: "One photo", when: "Mon 7 Dec, 15:00", base: "again",
      say: "I show TripPilot the photo. It checks the notice against my booking, and sees my meeting is at risk.",
      run: async (t) => {
        onChat = () => { replay("scan", 3200, t); return D.states.scan.last_run.run_id; };
        const w = frame.contentWindow, blob = await (await fetch("/static/notice-sample.png")).blob(), dt = new w.DataTransfer();
        if (t !== token) return;
        dt.items.add(new w.File([blob], "notice.png", { type: "image/png" }));
        el("file").files = dt.files; el("file").dispatchEvent(new w.Event("change"));
        await sleep(900); if (t !== token) return; spot("scan-strip");
        await sleep(3600); if (t === token) top();
      } },
    { chap: "Plan B", when: "Mon 7 Dec, 15:00", base: "scan", approve: true,
      say: "It already has the answer: a flight tomorrow morning, four hours before my meeting, at no extra fare. I say yes.",
      run: async () => spot("approval") },
    { chap: "Meeting saved", when: "Mon 7 Dec, 15:01", base: "rebook",
      say: "Meeting saved. It moved my stand visits too, and drafted messages to my customer and my manager.",
      run: async (t) => { top(); for (const id of ["visits", "drafts"]) { await sleep(2600); if (t !== token) return; spot(id); } } },
    { chap: "In Arabic", when: "Mon 7 Dec, 15:02", base: "rebook",
      say: "And my team in Riyadh can read it all in Arabic.",
      run: async () => {
        const keep = localStorage.getItem("lang"); if (doc().documentElement.dir !== "rtl") el("lang").click();
        keep == null ? localStorage.removeItem("lang") : localStorage.setItem("lang", keep);
        top(true); await sleep(250); top(true);
      } },
    { chap: "On time", when: "Tue 8 Dec, 14:00", base: "rebook",
      say: "Tuesday, two o'clock. I walk in on time. TripPilot did the work. I made the decisions.",
      scene: () => ({ mood: "good", stamp: "Dubai, Tuesday, 14:00", title: "Two o'clock. I walk in on time.", at: 100, extra: [
        node("div", { className: "facts" }, fact(secs("plan"), "to plan the trip"), fact(secs("scan"), "to find the rescue"), fact("SAR 0", "extra flight cost"), fact("2", "decisions, both mine")),
        node("a", { className: "btn go", href: "/", textContent: "Open the live demo" }), node("a", { className: "btn", href: "/ar", textContent: "Open the AR guide" }),
        node("p", { className: "note", textContent: "Recorded from a real run of the agent on Amazon Bedrock AgentCore, with the waiting time cut. Bookings, the airline notice and the meeting are simulated, and the stands are sample data." })] }) },
  ];

  // ---------- voice
  function pickVoice() {
    const v = speechSynthesis.getVoices().filter((x) => /^en/i.test(x.lang));
    voice = v.find((x) => /natural/i.test(x.name) && /andrew|brian|ryan|guy/i.test(x.name)) || v.find((x) => /natural/i.test(x.name)) || v.find((x) => /google/i.test(x.name)) || v[0] || null;
  }
  if (voiceOn) { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; }
  function speak(text) {
    if (!("speechSynthesis" in window)) return;
    speechSynthesis.cancel(); if (!voiceOn) return;
    const u = new SpeechSynthesisUtterance(text.replace(/GITEX/g, "Jytex").replace(/TripPilot/g, "Trip Pilot"));
    if (voice) { u.voice = voice; u.lang = voice.lang; }
    u.rate = 1.05; speechSynthesis.speak(u);
  }

  // ---------- moving between steps
  let moving = false;
  async function go(i) {
    if (i < 0 || i >= STEPS.length || moving) return;
    moving = true;
    try {
      const s = STEPS[i], t = ++token, back = i < at; at = i; onChat = onApprove = null; shown = null;
      $("bar").hidden = false; $("chap").textContent = s.chap; $("when").textContent = s.when; $("cap").textContent = s.say;
      [...$("prog").children].forEach((x, n) => { x.className = n < i ? "done" : n === i ? "on" : ""; });
      $("back").disabled = i === 0; $("next").textContent = i === STEPS.length - 1 ? "Start again" : "Next";
      speak(s.say);
      if (s.scene) scene(typeof s.scene === "function" ? s.scene() : s.scene);
      S = D.states[s.base];
      if (back) await load();  // going back: redraw the page from that point
      else { spot(null); await set(s.base); }
      if (!s.scene) hide();
      if (s.approve) onApprove = () => go(i + 1);
      if (s.run) s.run(t).catch((e) => console.error(e));
    } finally { moving = false; }
  }
  const next = () => (at === STEPS.length - 1 ? location.reload() : go(at + 1));
  function keys(e) {
    if (/^(TEXTAREA|INPUT)$/.test(e.target.tagName)) return;
    if (["ArrowRight", "PageDown"].includes(e.key)) { e.preventDefault(); next(); }
    if (["ArrowLeft", "PageUp"].includes(e.key)) { e.preventDefault(); go(at - 1); }
  }
  addEventListener("keydown", keys);
  $("next").onclick = next; $("back").onclick = () => go(at - 1);
  $("voice").onclick = () => { voiceOn = !voiceOn; $("voice").textContent = voiceOn ? "Voice on" : "Voice off"; $("voice").setAttribute("aria-pressed", voiceOn); if (!voiceOn) speechSynthesis.cancel(); };
  $("prog").append(...STEPS.map(() => document.createElement("i")));

  const start = node("button", { type: "button", className: "go", textContent: "Start the story", disabled: true });
  start.onclick = () => go(0);
  scene({ stamp: "A TripPilot story", title: "The meeting I almost missed", lead: "Sam flies from Riyadh to GITEX in Dubai. The agent does the work, and Sam makes the decisions.", at: 0,
    extra: [start, node("p", { className: "note", textContent: "Recorded from a real run of the agent. Press Next, or the right arrow key, to move on." })] });
  load().then(() => { start.disabled = false; });
})();
