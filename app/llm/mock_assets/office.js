// Animated AI Company office. Rendering (draw*) is separate from the simulation (Sim),
// which consumes task-board events {actor, kind, message}: from events.json offline, or
// later from GET /goals/{id}/events.
(() => {
  const cv = document.getElementById("office"), ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const ROLES = {
    ceo:      { label: "CEO",      color: "#ffb454", desk: [180, 170] },
    cto:      { label: "CTO",      color: "#7fd1ff", desk: [460, 170] },
    pm:       { label: "PM",       color: "#c3a6ff", desk: [740, 170] },
    engineer: { label: "Engineer", color: "#7ee787", desk: [300, 470] },
    qa:       { label: "QA",       color: "#ff7b9c", desk: [620, 470] },
  };
  const MEETING = { x: 900, y: 360, w: 300, h: 200 };
  const DOOR = { x: 1160, y: 60, w: 70, h: 120, open: 0 };

  const agents = Object.entries(ROLES).map(([id, r]) => ({
    id, ...r, x: r.desk[0], y: r.desk[1] + 50, tx: r.desk[0], ty: r.desk[1] + 50,
    bubble: "", bubbleT: 0, phase: Math.random() * 6,
  }));
  const byId = Object.fromEntries(agents.map(a => [a.id, a]));

  // ---------- simulation ----------
  const HANDOFF = { task_submitted: "qa", qa_pass: "ceo", qa_fail: "ceo", task_rejected: "engineer", plan_created: "engineer" };
  function applyEvent(ev) {
    const a = byId[ev.actor];
    if (a) { a.bubble = ev.message; a.bubbleT = 4; }
    const to = byId[HANDOFF[ev.kind]];
    if (a && to) walk(a, to.desk[0] + 60, to.desk[1] + 60, () => setTimeout(() => goHome(a), 900));
    if (ev.kind === "deploy_approved") DOOR.target = 1;
    if (ev.kind === "planning") agents.forEach(x => walk(x, MEETING.x + 40 + Math.random() * 220, MEETING.y + 60 + Math.random() * 100, () => setTimeout(() => goHome(x), 1500)));
    const li = document.createElement("li");
    li.innerHTML = `<b>${ev.actor}</b>`; li.append(ev.message);
    document.getElementById("events").prepend(li);
  }
  function walk(a, x, y, done) { a.tx = x; a.ty = y; a.onArrive = done; }
  function goHome(a) { walk(a, a.desk[0], a.desk[1] + 50); }

  async function loadEvents() {
    try { return await (await fetch("events.json")).json(); }
    catch { return [{ actor: "system", kind: "info", message: "events.json not found" }]; }
  }

  // ---------- rendering ----------
  function drawFloor() {
    ctx.fillStyle = "#2f3548"; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "#363d52"; ctx.lineWidth = 1;
    for (let x = 0; x < W; x += 40) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
    for (let y = 0; y < H; y += 40) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
    ctx.fillStyle = "#3a4260"; ctx.fillRect(MEETING.x, MEETING.y, MEETING.w, MEETING.h);
    ctx.fillStyle = "#5a6488"; ctx.beginPath(); ctx.ellipse(MEETING.x + 150, MEETING.y + 100, 90, 45, 0, 0, 7); ctx.fill();
    label("Meeting room", MEETING.x + 150, MEETING.y + 20, "#c9d1e8");
    ctx.fillStyle = "#4a3b2b"; ctx.fillRect(DOOR.x, DOOR.y, DOOR.w, DOOR.h);
    ctx.fillStyle = "#8b6b45"; ctx.fillRect(DOOR.x, DOOR.y, DOOR.w * (1 - DOOR.open), DOOR.h);
    label(DOOR.open > .9 ? "DEPLOYED" : "Deploy door", DOOR.x + 35, DOOR.y + DOOR.h + 18, DOOR.open > .9 ? "#7ee787" : "#c9d1e8");
  }
  function drawDesk(a, t) {
    const [x, y] = a.desk;
    ctx.fillStyle = "#6b5a45"; ctx.fillRect(x - 60, y - 10, 120, 40);
    ctx.fillStyle = "#1b1f2a"; ctx.fillRect(x - 22, y - 34, 44, 28);
    ctx.fillStyle = a.color; ctx.globalAlpha = .35 + .25 * Math.sin(t * 3 + a.phase); ctx.fillRect(x - 19, y - 31, 38, 22); ctx.globalAlpha = 1;
    label(a.label, x, y + 92, a.color);
  }
  function drawAgent(a, t) {
    const moving = Math.hypot(a.tx - a.x, a.ty - a.y) > 2;
    const bob = moving ? Math.abs(Math.sin(t * 12)) * 5 : Math.sin(t * 2 + a.phase) * 2;
    const blink = (t + a.phase) % 4 < .12;
    ctx.fillStyle = "rgba(0,0,0,.25)"; ctx.beginPath(); ctx.ellipse(a.x, a.y + 26, 16, 5, 0, 0, 7); ctx.fill();
    ctx.fillStyle = a.color; ctx.beginPath(); ctx.roundRect(a.x - 14, a.y - 6 - bob, 28, 30, 8); ctx.fill();
    ctx.fillStyle = "#f2d3b3"; ctx.beginPath(); ctx.arc(a.x, a.y - 16 - bob, 12, 0, 7); ctx.fill();
    ctx.fillStyle = "#222";
    if (blink) { ctx.fillRect(a.x - 6, a.y - 17 - bob, 4, 1); ctx.fillRect(a.x + 2, a.y - 17 - bob, 4, 1); }
    else { ctx.fillRect(a.x - 5, a.y - 19 - bob, 3, 3); ctx.fillRect(a.x + 3, a.y - 19 - bob, 3, 3); }
    if (!moving && Math.hypot(a.x - a.desk[0], a.y - a.desk[1] - 50) < 3) { // typing hands
      ctx.fillStyle = "#f2d3b3"; const k = Math.sin(t * 18 + a.phase) * 2;
      ctx.fillRect(a.x - 12, a.y - 30 + k, 6, 4); ctx.fillRect(a.x + 6, a.y - 30 - k, 6, 4);
    }
    if (a.bubbleT > 0) bubble(a.x, a.y - 50 - bob, a.bubble);
  }
  function bubble(x, y, text) {
    ctx.font = "12px system-ui"; const s = text.length > 34 ? text.slice(0, 33) + "…" : text;
    const w = ctx.measureText(s).width + 16;
    ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.roundRect(x - w / 2, y - 22, w, 22, 8); ctx.fill();
    ctx.beginPath(); ctx.moveTo(x - 5, y); ctx.lineTo(x + 5, y); ctx.lineTo(x, y + 7); ctx.fill();
    ctx.fillStyle = "#222"; ctx.textAlign = "center"; ctx.fillText(s, x, y - 7);
  }
  function label(s, x, y, c) { ctx.font = "bold 13px system-ui"; ctx.fillStyle = c; ctx.textAlign = "center"; ctx.fillText(s, x, y); }

  let last = performance.now();
  function frame(now) {
    const dt = Math.min(.05, (now - last) / 1000), t = now / 1000; last = now;
    for (const a of agents) {
      const dx = a.tx - a.x, dy = a.ty - a.y, d = Math.hypot(dx, dy), step = 160 * dt;
      if (d > step) { a.x += dx / d * step; a.y += dy / d * step; }
      else { a.x = a.tx; a.y = a.ty; if (a.onArrive) { const f = a.onArrive; a.onArrive = null; f(); } }
      a.bubbleT -= dt;
    }
    DOOR.open += ((DOOR.target || 0) - DOOR.open) * dt * 2;
    drawFloor(); agents.forEach(a => drawDesk(a, t));
    [...agents].sort((p, q) => p.y - q.y).forEach(a => drawAgent(a, t));
    document.getElementById("clock").textContent = new Date().toLocaleTimeString();
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  loadEvents().then(evs => {
    let i = 0;
    const tick = () => { applyEvent(evs[i % evs.length]); if (++i % evs.length === 0) DOOR.target = 0; };
    tick(); setInterval(tick, 2600);
  });
})();
