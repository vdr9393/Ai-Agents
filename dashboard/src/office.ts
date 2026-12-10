// Animated office renderer. Same look as the company's first job, but driven by real
// task-board events: each event makes its actor speak, and hand-offs make agents walk.
import type { CompanyEvent } from "./api";

type Role = "ceo" | "cto" | "pm" | "engineer" | "qa";
interface Walker {
  id: Role; label: string; color: string; desk: [number, number];
  x: number; y: number; tx: number; ty: number; bubble: string; bubbleT: number; phase: number;
  onArrive?: () => void;
}

const W = 1280, H = 720;
const ROLES: Record<Role, { label: string; color: string; desk: [number, number] }> = {
  ceo: { label: "CEO", color: "#ffb454", desk: [180, 170] },
  cto: { label: "CTO", color: "#7fd1ff", desk: [460, 170] },
  pm: { label: "PM", color: "#c3a6ff", desk: [740, 170] },
  engineer: { label: "Engineer", color: "#7ee787", desk: [300, 470] },
  qa: { label: "QA", color: "#ff7b9c", desk: [620, 470] },
};
const MEETING = { x: 900, y: 360, w: 300, h: 200 };
const DOOR = { x: 1160, y: 60, w: 70, h: 120 };

// Who carries work to whom after each kind of event.
const HANDOFF: Record<string, Role> = {
  spec_written: "cto", architecture_written: "ceo", plan_created: "engineer",
  task_submitted: "cto", changes_requested: "engineer", code_approved: "qa",
  qa_pass: "ceo", qa_fail: "ceo", task_rejected: "engineer",
  strategies_proposed: "qa", desk_decision: "engineer",
};

export interface Office { apply(ev: CompanyEvent): void; reset(): void; destroy(): void; }

export function createOffice(canvas: HTMLCanvasElement): Office {
  const ctx = canvas.getContext("2d")!;
  canvas.width = W; canvas.height = H;
  let doorOpen = 0, doorTarget = 0, raf = 0, last = performance.now();
  const agents: Walker[] = (Object.keys(ROLES) as Role[]).map((id) => {
    const r = ROLES[id];
    return { id, ...r, x: r.desk[0], y: r.desk[1] + 50, tx: r.desk[0], ty: r.desk[1] + 50,
      bubble: "", bubbleT: 0, phase: Math.random() * 6 };
  });
  const byId = Object.fromEntries(agents.map((a) => [a.id, a])) as Record<Role, Walker>;

  const walk = (a: Walker, x: number, y: number, done?: () => void) => { a.tx = x; a.ty = y; a.onArrive = done; };
  const goHome = (a: Walker) => walk(a, a.desk[0], a.desk[1] + 50);

  function apply(ev: CompanyEvent) {
    if (ev.kind === "llm_call") return;
    const a = byId[ev.actor as Role];
    if (a) { a.bubble = ev.message.split("\n")[0]; a.bubbleT = 5; }
    const to = byId[HANDOFF[ev.kind]];
    if (a && to && to !== a) walk(a, to.desk[0] + 60, to.desk[1] + 60, () => setTimeout(() => goHome(a), 900));
    if (ev.kind === "spec_started" || ev.kind === "planning")
      agents.forEach((x) => walk(x, MEETING.x + 40 + Math.random() * 220, MEETING.y + 60 + Math.random() * 100,
        () => setTimeout(() => goHome(x), 1800)));
    if (ev.kind === "deploy_approved") doorTarget = 1;
  }

  function label(s: string, x: number, y: number, c: string) {
    ctx.font = "bold 13px system-ui"; ctx.fillStyle = c; ctx.textAlign = "center"; ctx.fillText(s, x, y);
  }
  function drawFloor() {
    ctx.fillStyle = "#2f3548"; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "#363d52"; ctx.lineWidth = 1;
    for (let x = 0; x < W; x += 40) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
    for (let y = 0; y < H; y += 40) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
    ctx.fillStyle = "#3a4260"; ctx.fillRect(MEETING.x, MEETING.y, MEETING.w, MEETING.h);
    ctx.fillStyle = "#5a6488"; ctx.beginPath(); ctx.ellipse(MEETING.x + 150, MEETING.y + 100, 90, 45, 0, 0, 7); ctx.fill();
    label("Meeting room", MEETING.x + 150, MEETING.y + 20, "#c9d1e8");
    ctx.fillStyle = "#4a3b2b"; ctx.fillRect(DOOR.x, DOOR.y, DOOR.w, DOOR.h);
    ctx.fillStyle = "#8b6b45"; ctx.fillRect(DOOR.x, DOOR.y, DOOR.w * (1 - doorOpen), DOOR.h);
    const open = doorOpen > 0.9;
    label(open ? "DEPLOYED" : "Deploy door", DOOR.x + 35, DOOR.y + DOOR.h + 18, open ? "#7ee787" : "#c9d1e8");
  }
  function drawDesk(a: Walker, t: number) {
    const [x, y] = a.desk;
    ctx.fillStyle = "#6b5a45"; ctx.fillRect(x - 60, y - 10, 120, 40);
    ctx.fillStyle = "#1b1f2a"; ctx.fillRect(x - 22, y - 34, 44, 28);
    ctx.globalAlpha = 0.35 + 0.25 * Math.sin(t * 3 + a.phase); ctx.fillStyle = a.color;
    ctx.fillRect(x - 19, y - 31, 38, 22); ctx.globalAlpha = 1;
    label(a.label, x, y + 92, a.color);
  }
  function bubble(x: number, y: number, text: string) {
    ctx.font = "12px system-ui";
    const s = text.length > 40 ? text.slice(0, 39) + "…" : text;
    const w = ctx.measureText(s).width + 16;
    ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.roundRect(x - w / 2, y - 22, w, 22, 8); ctx.fill();
    ctx.beginPath(); ctx.moveTo(x - 5, y); ctx.lineTo(x + 5, y); ctx.lineTo(x, y + 7); ctx.fill();
    ctx.fillStyle = "#222"; ctx.textAlign = "center"; ctx.fillText(s, x, y - 7);
  }
  function drawAgent(a: Walker, t: number) {
    const moving = Math.hypot(a.tx - a.x, a.ty - a.y) > 2;
    const bob = moving ? Math.abs(Math.sin(t * 12)) * 5 : Math.sin(t * 2 + a.phase) * 2;
    const blink = (t + a.phase) % 4 < 0.12;
    ctx.fillStyle = "rgba(0,0,0,.25)"; ctx.beginPath(); ctx.ellipse(a.x, a.y + 26, 16, 5, 0, 0, 7); ctx.fill();
    ctx.fillStyle = a.color; ctx.beginPath(); ctx.roundRect(a.x - 14, a.y - 6 - bob, 28, 30, 8); ctx.fill();
    ctx.fillStyle = "#f2d3b3"; ctx.beginPath(); ctx.arc(a.x, a.y - 16 - bob, 12, 0, 7); ctx.fill();
    ctx.fillStyle = "#222";
    if (blink) { ctx.fillRect(a.x - 6, a.y - 17 - bob, 4, 1); ctx.fillRect(a.x + 2, a.y - 17 - bob, 4, 1); }
    else { ctx.fillRect(a.x - 5, a.y - 19 - bob, 3, 3); ctx.fillRect(a.x + 3, a.y - 19 - bob, 3, 3); }
    if (!moving && Math.hypot(a.x - a.desk[0], a.y - a.desk[1] - 50) < 3) {
      const k = Math.sin(t * 18 + a.phase) * 2; ctx.fillStyle = "#f2d3b3";
      ctx.fillRect(a.x - 12, a.y - 30 + k, 6, 4); ctx.fillRect(a.x + 6, a.y - 30 - k, 6, 4);
    }
    if (a.bubbleT > 0) bubble(a.x, a.y - 50 - bob, a.bubble);
  }
  function frame(now: number) {
    const dt = Math.min(0.05, (now - last) / 1000), t = now / 1000; last = now;
    for (const a of agents) {
      const dx = a.tx - a.x, dy = a.ty - a.y, d = Math.hypot(dx, dy), step = 160 * dt;
      if (d > step) { a.x += (dx / d) * step; a.y += (dy / d) * step; }
      else { a.x = a.tx; a.y = a.ty; const f = a.onArrive; a.onArrive = undefined; f?.(); }
      a.bubbleT -= dt;
    }
    doorOpen += (doorTarget - doorOpen) * dt * 2;
    drawFloor(); agents.forEach((a) => drawDesk(a, t));
    [...agents].sort((p, q) => p.y - q.y).forEach((a) => drawAgent(a, t));
    raf = requestAnimationFrame(frame);
  }
  raf = requestAnimationFrame(frame);

  return {
    apply,
    reset() { doorTarget = 0; doorOpen = 0; agents.forEach((a) => { goHome(a); a.bubbleT = 0; }); },
    destroy() { cancelAnimationFrame(raf); },
  };
}
