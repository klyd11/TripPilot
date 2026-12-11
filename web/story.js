/* Story mode: Sam's trip, told in the first person. It drives the real page in the frame, so every answer comes
   from the live agent. The viewer presses the approvals. Add ?auto=1 to press them automatically. */
(() => {
  const $ = (id) => document.getElementById(id), frame = $("app"), q = new URLSearchParams(location.search);
  const AUTO = q.has("auto"), FAST = q.has("fast");
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const CH = ["The ask", "My decision", "Asking twice", "The bad news", "Plan B", "Meeting saved", "In Arabic", "At GITEX"];
  let voiceOn = true, paused = false, skip = null, t0 = 0, facts = {}, timer = null;

  // ---------- voice and captions
  let voice = null;
  function pickVoice() {
    const v = speechSynthesis.getVoices().filter((x) => /^en/i.test(x.lang));
    voice = v.find((x) => /natural/i.test(x.name) && /andrew|brian|ryan|guy/i.test(x.name)) || v.find((x) => /natural/i.test(x.name)) || v.find((x) => /google uk english male/i.test(x.name)) || v.find((x) => /google/i.test(x.name)) || v[0] || null;
  }
  if ("speechSynthesis" in window) { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; } else voiceOn = false;
  function speak(text) {  // resolves when the line has been heard, read, or skipped
    return new Promise((done) => {
      const words = text.split(/\s+/).length, read = FAST ? 500 : 900 + words * 340;
      let over = false, id;
      const end = () => { if (over) return; over = true; clearTimeout(id); skip = null; speechSynthesis && speechSynthesis.cancel(); done(); };
      skip = end;
      if (!voiceOn || FAST) { id = setTimeout(end, read); return; }
      const u = new SpeechSynthesisUtterance(text.replace(/LS 401/g, "L S 4 oh 1").replace(/GH 211/g, "G H 2 11").replace(/\bSAR\b/g, "riyals").replace(/GITEX/g, "Jytex"));
      if (voice) { u.voice = voice; u.lang = voice.lang; }
      u.rate = 1.04; u.onend = () => setTimeout(end, 250);
      u.onerror = () => { clearTimeout(id); id = setTimeout(end, read); };
      speechSynthesis.speak(u);
      id = setTimeout(end, read * 1.7 + 2500);  // some browsers never fire onend
    });
  }
  async function say(text) { while (paused) await sleep(150); $("cap").className = ""; $("cap").textContent = text; await speak(text); }
  function turn(text) { $("cap").className = "turn"; $("cap").textContent = text; if (voiceOn && !FAST) speechSynthesis.speak(Object.assign(new SpeechSynthesisUtterance("Your turn."), voice ? { voice, lang: voice.lang } : {})); }
  function button(label) {  // shows the yellow button and waits for it
    return new Promise((r) => { const b = $("act"); b.textContent = label; b.hidden = false; b.onclick = () => { b.hidden = true; r(); }; });
  }

  // ---------- the real page
  const api = async (p, body) => { const r = await fetch(p, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "HTTP " + r.status); return r.json(); };
  const doc = () => frame.contentDocument, el = (id) => doc().getElementById(id);
  function fit() {
    const w = innerWidth, h = $("stage").clientHeight, k = Math.min(1, Math.max(0.72, h / 900));
    frame.style.width = w / k + "px"; frame.style.height = h / k + "px"; frame.style.transform = `scale(${k})`;
  }
  addEventListener("resize", fit);
  const load = (url) => new Promise((r) => { frame.onload = () => { const s = doc().createElement("style"); s.textContent = "html{scrollbar-width:none}[data-spot]{position:relative!important;z-index:20!important;outline:5px solid #F5B83D!important;outline-offset:5px;border-radius:12px;box-shadow:0 0 0 200vmax rgba(13,29,53,.5)!important;transition:box-shadow .4s}"; doc().head.append(s); r(); }; frame.src = url; });
  function spot(id) {
    doc().querySelectorAll("[data-spot]").forEach((x) => x.removeAttribute("data-spot"));
    if (!id) return;
    const n = el(id); if (!n || n.hidden) return;
    n.setAttribute("data-spot", "");
    const r = n.getBoundingClientRect(), H = frame.contentWindow.innerHeight;
    frame.contentWindow.scrollBy({ top: r.height > H - 60 ? r.top - 20 : r.top - (H - r.height) / 2, behavior: "smooth" });
  }
  const top = (now) => { spot(null); frame.contentWindow.scrollTo({ top: 0, behavior: now ? "instant" : "smooth" }); };
  async function until(ok, what) {  // polls the real state; offers to keep waiting if the agent is slow
    for (let i = 0; ; i++) {
      let s = null; try { s = await api("/api/state"); } catch { /* keep trying */ }
      if (s && ok(s)) { await sleep(900); return s; }
      if (s && s.last_run && s.last_run.status === "error" && i > 2) { turn("The agent hit an error on " + what + ". Restart the story to try again."); await button("Restart"); location.reload(); await sleep(1e9); }
      if (i === 90) turn("Still waiting for the agent on " + what + "...");
      await sleep(1000);
    }
  }
  async function type(text) {
    const box = el("chat-input"); spot("form"); box.value = "";
    for (let i = 0; i < text.length; i += 2) { box.value = text.slice(0, i + 2); await sleep(FAST ? 1 : 22); }
    await sleep(500); spot(null); el("send").click();
  }
  async function approve(text, ok, what) {
    await until((s) => s.pending && !s.busy, what); spot("approval"); turn(text);
    if (AUTO) { await sleep(FAST ? 600 : 2500); el("btn-yes").click(); }
    let no = 0;
    const s = await until((x) => { if (x.pending || x.busy) no = 0; else if (!ok(x)) no++; return ok(x) || no > 3; }, what);
    if (!ok(s)) { spot(null); await say("I said not now, so nothing was booked or changed. That is the point: it only acts when I agree."); await button("Restart the story"); location.reload(); await sleep(1e9); }
    spot(null); return s;
  }

  // ---------- scenes
  function chapter(i, when) { $("chap").textContent = CH[i]; $("when").textContent = when; [...$("prog").children].forEach((x, n) => { x.className = n < i ? "done" : n === i ? "on" : ""; }); }
  function scene(o) {
    $("scene").className = "scene " + (o.mood || ""); $("stamp").textContent = o.stamp; $("title").textContent = o.title; $("lead").textContent = o.lead || "";
    $("extra").replaceChildren(...(o.extra || [])); $("dot").style.top = `calc(${o.at}% - 13px)`;
  }
  const hide = async () => { $("scene").classList.add("off"); await sleep(600); };
  const node = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };

  async function play() {
    t0 = Date.now(); clearInterval(timer);
    timer = setInterval(() => { const s = Math.floor((Date.now() - t0) / 1000); $("clock").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }, 500);
    $("bar").hidden = false; facts = {};
    localStorage.setItem("lang", "en");
    const fresh = api("/api/reset", {}).then(() => load("/")).then(fit);

    chapter(0, "Tue 1 Dec, 10:00");
    scene({ stamp: "Riyadh, one week before", title: "I'm Sam. I have one meeting I can't miss.", lead: "Tuesday 8 December, 14:00, at GITEX in Dubai.", at: 4 });
    await say("Hi, I'm Sam. I live in Riyadh. Next Tuesday, at two o'clock, I meet a customer at GITEX in Dubai.");
    await say("Usually that means flight sites, hotel sites and a travel policy I never finish reading. Today I just say what I need.");
    await fresh; await hide();
    await type("I have a meeting at GITEX on Tuesday at 2 pm. Fly me from Riyadh on Monday after work, back on Friday night, and find a hotel with free cancellation.");
    await sleep(1500); spot("steps");
    await say("Look at the right side. Those are its real steps, as they happen.");
    await say("It reads my profile and the company policy, searches flights both ways, and checks that I land before the meeting.");
    let s = await until((x) => x.pending && x.pending.action === "confirm_trip" && !x.busy, "the plan");
    facts.plan = s.last_run && s.last_run.duration_s;

    chapter(1, "Tue 1 Dec, 10:00");
    spot("approval");
    await say(`${facts.plan ? `${Math.round(facts.plan)} seconds` : "A moment"} later I have flights, a hotel with free cancellation, and one total.`);
    if (s.backup_plan) await say("It even has a Plan B, in case my flight gets cancelled. Remember that one.");
    await say("But nothing is booked yet. It can suggest. Only I can say yes.");
    s = await approve("Your turn. You are Sam: press \"Yes, book it\".", (x) => x.trip && x.trip.status === "Confirmed" && !x.busy, "the booking");
    top(); await say("Booked. I land sixteen and a half hours before my meeting. Plenty of time.");

    chapter(2, "Tue 1 Dec, evening");
    const before = s.last_run && s.last_run.run_id, trip = s.trip.trip_id;
    await say("That evening I can't remember if I booked it. So I ask again.");
    await type("Please book this trip again.");
    s = await until((x) => x.last_run && x.last_run.run_id !== before && x.last_run.status === "done" && !x.busy, "the second request");
    spot("chat");
    await say(s.trip && s.trip.trip_id === trip && !s.pending ? "It doesn't book twice. It finds the trip I already have, and tells me so." : "It checks the trip I already have before doing anything.");

    chapter(3, "Mon 7 Dec, 15:00"); spot(null);
    const img = node("img", { src: "/static/notice-sample.png", alt: "Gulf Horizon Air notice: flight GH 211, Riyadh to Dubai, 7 December 2026, 18:40, cancelled" });
    scene({ mood: "bad", stamp: "Riyadh, the day I fly", title: "Then my phone buzzes.", at: 72, extra: [node("div", { className: "phone" }, img)] });
    await say("Monday, three in the afternoon. My bag is packed. Then my phone buzzes.");
    await say("My flight tonight is cancelled. The meeting is tomorrow.");
    await hide();
    await say("I don't call anyone. I just show TripPilot the photo.");
    const blob = await (await fetch("/static/notice-sample.png")).blob(), dt = new (frame.contentWindow.DataTransfer)();
    dt.items.add(new (frame.contentWindow.File)([blob], "notice.png", { type: "image/png" }));
    el("file").files = dt.files; el("file").dispatchEvent(new (frame.contentWindow.Event)("change"));
    await sleep(2500); spot("scan-strip");
    await say("It doesn't simply believe the photo. It checks the flight number and the date against my booking first.");
    top(); await say("Now it knows my meeting is at risk, and it looks for a way to save it.");
    s = await until((x) => x.pending && x.pending.action === "rebook" && !x.busy, "the rescue");
    facts.rescue = s.last_run && s.last_run.duration_s;

    chapter(4, "Mon 7 Dec, 15:00"); spot("approval");
    await say("And here it is. The Plan B from day one: LS 401, tomorrow morning. I land at nine forty five.");
    await say("That's four hours and fifteen minutes before the meeting, and the new flight costs me nothing extra.");
    await say("It's honest about the bad part too. Tonight's hotel night can't be refunded.");
    s = await approve("Your turn again. Press \"Yes, rebook me\".", (x) => x.trip && x.trip.status === "Rescued" && !x.busy, "the rebooking");
    facts.hotel = s.rescue_summary;

    chapter(5, "Mon 7 Dec, 15:01"); top();
    await say("Meeting saved. One photo and one yes.");
    if (s.visits && (s.visits.visits || []).length) { spot("visits"); await say("It also moved the stands I wanted to visit, so they fit after I land."); }
    if (s.drafts) { spot("drafts"); await say("And it wrote to my customer and my manager, in English and Arabic. It hasn't sent anything. I read it first."); }

    chapter(6, "Mon 7 Dec, 15:02"); top(true); el("lang").click(); await sleep(300); top(true);
    await say("My team in Riyadh can open the same trip in Arabic, right to left.");
    el("lang").click();

    chapter(7, "Tue 8 Dec, 11:30");
    scene({ stamp: "Dubai, GITEX", title: "I made it. Now, which stand?", lead: "Hold a TripPilot stand sign up to the camera.", at: 92 });
    await say("Tuesday. I'm at GITEX, with time to spare. I can point my camera at a stand sign, and it tells me why that stand matters to me.");
    if (!AUTO) {
      const skipAr = node("button", { type: "button", textContent: "Skip this part" }), openAr = node("button", { type: "button", className: "go", textContent: "Open the AR guide" });
      $("extra").replaceChildren(openAr, skipAr);
      const want = await new Promise((r) => { openAr.onclick = () => r(true); skipAr.onclick = () => r(false); });
      if (want) { await load("/ar"); await hide(); turn("Allow the camera and hold up a stand sign. Press Continue when you are done."); await button("Continue"); }
      frame.src = "about:blank";  // also turns the camera off
    }

    [...$("prog").children].forEach((x) => { x.className = "done"; });
    $("chap").textContent = "On time"; $("when").textContent = "Tue 8 Dec, 14:00";
    const f = (v, k) => node("div", {}, node("strong", { textContent: v }), node("span", { textContent: k }));
    const sec = (v) => (v == null ? "-" : Number(v).toFixed(1) + " s");
    scene({ mood: "good", stamp: "Dubai, Tuesday, 14:00", title: "Two o'clock. I walk in on time.", at: 100, extra: [
      node("div", { className: "facts" }, f(sec(facts.plan), "to plan the trip"), f(sec(facts.rescue), "to find the rescue"), f("SAR 0", "extra flight cost"), f("2", "decisions, both mine")),
      node("p", { className: "note", textContent: "The seconds are from this run. The agent runs on Amazon Bedrock AgentCore. Bookings, the airline notice and the meeting are simulated, and the stands are sample data." })] });
    await say("Two o'clock. I walk in on time. TripPilot did the work. I made the decisions.");
    clearInterval(timer); $("cap").textContent = "The end. Thank you for travelling with Sam.";
    await button("Play again"); location.reload();
  }

  // ---------- controls
  $("next").onclick = () => skip && skip();
  $("pause").onclick = () => { paused = !paused; $("pause").textContent = paused ? "Resume" : "Pause"; $("pause").setAttribute("aria-pressed", paused); if (voiceOn) paused ? speechSynthesis.pause() : speechSynthesis.resume(); };
  $("voice").onclick = () => { voiceOn = !voiceOn; $("voice").textContent = voiceOn ? "Voice on" : "Voice off"; $("voice").setAttribute("aria-pressed", voiceOn); if (!voiceOn) speechSynthesis.cancel(); };
  $("prog").append(...CH.map(() => document.createElement("i")));
  const start = node("button", { type: "button", className: "go", textContent: "Start the story" });
  start.onclick = () => play().catch((e) => { $("bar").hidden = false; turn("The story stopped: " + e.message); button("Restart").then(() => location.reload()); });
  scene({ stamp: "A TripPilot story, about 4 minutes", title: "The meeting I almost missed", lead: "You are Sam. You fly from Riyadh to GITEX in Dubai. The agent does the work, and you make the decisions.", at: 0,
    extra: [start, node("p", { className: "note", textContent: "This uses the live agent. Starting clears the current demo trip. Turn your sound on for the voice." })] });
})();
