/* AR stand guide. Tracks our printed QR signs in the camera picture and draws a card on them.
   Only codes "GITEX-DEMO:S1" to "S8" are recognised. Nothing in a code is ever opened or executed.
   Camera pictures stay in this page: they are never stored or sent anywhere. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const STANDS = {
    S1: ["Noor AI Labs", ["AI"], 1], S2: ["PayBridge", ["fintech"], 2], S3: ["CipherDune", ["cybersecurity"], 2],
    S4: ["MedPulse", ["health"], 3], S5: ["SkyStack", ["cloud"], 1], S6: ["RoboWadi", ["robotics"], 4],
    S7: ["LedgerLeaf", ["fintech", "AI"], 2], S8: ["VoiceOasis", ["AI"], 3],
  };
  const TEXT = {
    en: {
      title: "AR guide", close: "Close", sample: "Sample stands for demo", point: "Point the camera at a stand sign.",
      hall: "Hall", matches: "Matches", nomatch: "Not one of your interests", inplan: "In your plan", notplan: "Not in your plan",
      add: "Add to my plan", added: "Already in your plan", working: "Asking the agent...", starting: "Starting the camera...",
      nocam: "The camera is not available, so here is the stand list.", busy: "The agent is still working. Please wait.",
      fail: "That did not work. Please try again.",
      topics: { AI: "AI", fintech: "fintech", cybersecurity: "cybersecurity", health: "health", cloud: "cloud", robotics: "robotics" },
      days: ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"], ask: (n) => `Add ${n} to my GITEX visits`,
    },
    ar: {
      title: "دليل الواقع المعزز", close: "إغلاق", sample: "أجنحة نموذجية للعرض", point: "وجّه الكاميرا نحو لافتة الجناح.",
      hall: "القاعة", matches: "يطابق", nomatch: "ليس ضمن اهتماماتك", inplan: "في خطتك", notplan: "ليس في خطتك",
      add: "أضف إلى خطتي", added: "موجود في خطتك", working: "جارٍ سؤال الوكيل...", starting: "جارٍ تشغيل الكاميرا...",
      nocam: "الكاميرا غير متاحة، وهذه قائمة الأجنحة.", busy: "الوكيل ما زال يعمل. يرجى الانتظار.",
      fail: "لم ينجح ذلك. حاول مرة أخرى.",
      topics: { AI: "الذكاء الاصطناعي", fintech: "التقنية المالية", cybersecurity: "الأمن السيبراني", health: "الصحة", cloud: "السحابة", robotics: "الروبوتات" },
      days: ["الأحد", "الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت"], ask: (n) => `أضف ${n} إلى زياراتي في جيتكس`,
    },
  };
  let saved = null;
  try { saved = localStorage.getItem("lang"); } catch { /* storage blocked */ }
  const want = new URLSearchParams(location.search).get("lang") || saved;
  const lang = want === "ar" ? "ar" : "en", T = TEXT[lang], rtl = lang === "ar";
  document.documentElement.lang = lang;
  document.documentElement.dir = rtl ? "rtl" : "ltr";
  document.title = T.title + " - TripPilot";
  $("title").textContent = T.title; $("close").textContent = T.close; $("sample").textContent = T.sample;

  let interests = ["AI", "fintech"], visits = [], busy = false, stream = null, shown = null, stopped = false;

  function info(id) {
    const [name, topics, hall] = STANDS[id];
    const low = interests.map((x) => String(x).toLowerCase());
    const hit = topics.filter((x) => low.includes(x.toLowerCase()));
    const v = visits.find((x) => x.stand_id === id);
    return {
      id, name, hall: `${T.hall} ${hall}`, inPlan: !!v,
      match: hit.length ? `${T.matches}: ${hit.map((x) => T.topics[x]).join(rtl ? "، " : ", ")}` : T.nomatch,
      plan: v ? `${T.inplan}: ${T.days[new Date(v.date + "T00:00:00Z").getUTCDay()]} ${v.start}` : T.notplan,
    };
  }

  async function api(path, body) {
    const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(r.status === 409 ? T.busy : (typeof j.detail === "string" ? j.detail : T.fail));
    return j;
  }
  async function refresh() {
    try {
      const v = (await api("/api/state")).visits;
      if (v) {
        if (Array.isArray(v.interests) && v.interests.length) interests = v.interests;
        visits = Array.isArray(v.visits) ? v.visits : [];
      }
    } catch { /* keep the last known plan */ }
    paintPanel(); if (!$("fallback").hidden) paintList();
  }

  function say(text) { $("result").textContent = text; $("result").hidden = !text; }
  async function add(id) {
    if (busy) return;
    busy = true; say(T.working); paintPanel(); if (!$("fallback").hidden) paintList();
    try {
      const { run_id } = await api("/api/chat", { message: T.ask(STANDS[id][0]), lang });
      for (;;) {
        await new Promise((r) => setTimeout(r, 1000));
        if (stopped) return;
        const run = await api(`/api/runs/${run_id}`);
        if (run.status === "done") { say(String(run.reply || "").replace(/\*\*/g, "")); break; }
        if (run.status !== "running") throw new Error(T.fail);
      }
    } catch (e) { say(e.message || T.fail); }
    busy = false;
    await refresh();
  }

  function paintPanel() {
    $("panel").hidden = !shown;
    if (!shown) return;
    const i = info(shown);
    $("p-name").textContent = i.name; $("p-meta").textContent = i.hall; $("p-match").textContent = i.match;
    $("p-plan").textContent = i.plan; $("p-plan").className = "plan" + (i.inPlan ? "" : " out");
    $("add").textContent = i.inPlan ? T.added : T.add;
    $("add").disabled = busy || i.inPlan;
  }
  $("add").onclick = () => shown && add(shown);

  function paintList() {
    $("list").replaceChildren(...Object.keys(STANDS).map((id) => {
      const i = info(id), li = document.createElement("li"), d = document.createElement("div"), b = document.createElement("button");
      for (const [tag, text] of [["strong", i.name], ["span", `${i.hall} · ${i.match}`], ["span", i.plan]]) {
        const e = document.createElement(tag); e.textContent = text; d.append(e);
      }
      b.type = "button"; b.className = "btn primary"; b.textContent = i.inPlan ? T.added : T.add; b.disabled = busy || i.inPlan;
      b.setAttribute("aria-label", `${b.textContent}: ${i.name}`);
      b.onclick = () => add(id);
      li.append(d, b); return li;
    }));
  }
  function fallback() {
    $("hint").hidden = true; $("fb-note").textContent = T.nocam; $("fallback").hidden = false; paintList();
  }

  // ---------- camera and tracking
  const video = $("video"), cv = $("overlay"), g = cv.getContext("2d");
  const scan = document.createElement("canvas"), sg = scan.getContext("2d", { willReadFrequently: true });
  let smooth = null, lastSeen = 0, lastScan = 0;

  function toScreen(p, k) {  // scan pixels -> screen, matching object-fit: cover
    const W = innerWidth, H = innerHeight, s = Math.max(W / video.videoWidth, H / video.videoHeight);
    return { x: (p.x / k) * s + (W - video.videoWidth * s) / 2, y: (p.y / k) * s + (H - video.videoHeight * s) / 2 };
  }
  function detect(now) {
    const k = Math.min(1, 640 / video.videoWidth);
    scan.width = Math.round(video.videoWidth * k); scan.height = Math.round(video.videoHeight * k);
    sg.drawImage(video, 0, 0, scan.width, scan.height);
    const c = jsQR(sg.getImageData(0, 0, scan.width, scan.height).data, scan.width, scan.height, { inversionAttempts: "dontInvert" });
    const m = c && /^GITEX-DEMO:(S[1-8])$/.exec(c.data);
    if (!m) return;
    const l = c.location;
    const q = [l.topLeftCorner, l.topRightCorner, l.bottomRightCorner, l.bottomLeftCorner].map((p) => toScreen(p, k));
    lastSeen = now;
    if (shown !== m[1] || !smooth) { smooth = q.map((p) => ({ ...p })); smooth.target = q; }
    smooth.target = q;
    if (shown !== m[1]) { shown = m[1]; if (!busy) say(""); $("hint").hidden = true; paintPanel(); }
  }
  function fit(text, size, max, weight) {
    const f = (s) => { g.font = `${weight} ${s}px "IBM Plex Sans","IBM Plex Sans Arabic","Segoe UI",Tahoma,sans-serif`; };
    f(size); while (size > 9 && g.measureText(text).width > max) f(--size);
  }
  function card(now) {
    if (!shown || !smooth || now - lastSeen > 900) return;
    const q = smooth;
    smooth.target.forEach((p, n) => { q[n].x += (p.x - q[n].x) * 0.35; q[n].y += (p.y - q[n].y) * 0.35; });
    const i = info(shown);
    const side = Math.hypot(q[1].x - q[0].x, q[1].y - q[0].y);
    const angle = Math.atan2(q[1].y - q[0].y, q[1].x - q[0].x);
    const w = Math.min(Math.max(side * 1.9, 260), innerWidth * 0.8), h = w * 0.52, pad = w * 0.06;
    g.save();
    g.globalAlpha = Math.min(1, (900 - (now - lastSeen)) / 250);
    g.strokeStyle = "#00707c"; g.lineWidth = 5; g.lineJoin = "round";
    g.beginPath(); q.forEach((p, n) => (n ? g.lineTo(p.x, p.y) : g.moveTo(p.x, p.y))); g.closePath(); g.stroke();
    g.translate((q[0].x + q[1].x) / 2, (q[0].y + q[1].y) / 2); g.rotate(angle); g.translate(-w / 2, -h - side * 0.1);
    g.fillStyle = "#ffffff"; g.beginPath(); g.roundRect(0, 0, w, h, 12); g.fill(); g.lineWidth = 3; g.stroke();
    g.textBaseline = "middle"; g.direction = rtl ? "rtl" : "ltr"; g.textAlign = rtl ? "right" : "left";
    const x = rtl ? w - pad : pad, max = w - 2 * pad;
    [[i.name, 0.2, 0.125, "700", "#10233f"], [i.hall, 0.42, 0.078, "400", "#10233f"], [i.match, 0.62, 0.078, "600", "#00707c"],
      [i.plan, 0.83, 0.078, "700", i.inPlan ? "#0b7a4b" : "#8a4b00"]].forEach(([text, y, size, weight, color]) => {
      fit(text, Math.round(w * size), max, weight); g.fillStyle = color; g.fillText(text, x, h * y);
    });
    g.restore();
  }
  function loop(now) {
    if (stopped) return;
    const d = devicePixelRatio || 1;
    if (cv.width !== Math.round(innerWidth * d) || cv.height !== Math.round(innerHeight * d)) {
      cv.width = Math.round(innerWidth * d); cv.height = Math.round(innerHeight * d);
    }
    g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, innerWidth, innerHeight);
    if (video.readyState >= 2 && video.videoWidth) {
      if (now - lastScan > 60) { lastScan = now; detect(now); }
      card(now);
    }
    requestAnimationFrame(loop);
  }

  function stop() {
    stopped = true;
    if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
    video.srcObject = null;
  }
  async function start() {
    stopped = false;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return fallback();
    $("hint").textContent = T.starting; $("hint").hidden = false;
    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } } });
      if (stopped) { s.getTracks().forEach((t) => t.stop()); return; }
      stream = s; video.srcObject = s; await video.play();
      $("hint").textContent = T.point;
      requestAnimationFrame(loop);
    } catch { if (!stopped) fallback(); }
  }
  $("close").addEventListener("click", stop);
  addEventListener("pagehide", stop);
  addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });

  refresh(); setInterval(() => { if (!stopped && !busy) refresh(); }, 5000);
  start();
})();
