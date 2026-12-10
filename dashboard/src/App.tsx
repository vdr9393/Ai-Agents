import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, getToken, setToken, type AgentInfo, type ChatResult, type CompanyEvent,
  type Deploy, type Goal, type TaskStatus } from "./api";
import { createOffice, type Office } from "./office";
import Trading from "./Trading";

const POLL_MS = 2000;
const COLUMNS: { status: TaskStatus; label: string }[] = [
  { status: "todo", label: "To do" }, { status: "in_progress", label: "Engineer" },
  { status: "in_code_review", label: "CTO review" }, { status: "in_review", label: "QA" },
  { status: "awaiting_ceo", label: "CEO" }, { status: "done", label: "Done" }, { status: "failed", label: "Failed" },
];
const ROLE_COLOR: Record<string, string> = {
  ceo: "#ffb454", cto: "#7fd1ff", pm: "#c3a6ff", engineer: "#7ee787", qa: "#ff7b9c",
  human: "#ffffff", system: "#9aa3b8",
};

export function errText(e: unknown) {
  if (e instanceof ApiError && e.status === 401) return "Needs the approval token (Settings).";
  return e instanceof Error ? e.message : String(e);
}

/** Polls one goal: details, agents, new events. */
export function useGoal(goalId: number | null) {
  const [goal, setGoal] = useState<Goal | null>(null);
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [events, setEvents] = useState<CompanyEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const lastId = useRef(0);
  const listeners = useRef<((e: CompanyEvent[], initial: boolean) => void)[]>([]);

  useEffect(() => {
    setGoal(null); setAgents([]); setEvents([]); lastId.current = 0;
    if (goalId == null) return;
    let stop = false, first = true;
    const tick = async () => {
      try {
        const [g, a, ev] = await Promise.all([api.goal(goalId), api.agents(goalId), api.events(goalId, lastId.current)]);
        if (stop) return;
        setGoal(g); setAgents(a); setError(null);
        if (ev.length) {
          lastId.current = ev[ev.length - 1].id;
          setEvents((old) => [...old, ...ev].slice(-500));
        }
        listeners.current.forEach((f) => f(ev, first));
        first = false;
      } catch (e) { if (!stop) setError(errText(e)); }
    };
    tick();
    const t = setInterval(tick, POLL_MS);
    return () => { stop = true; clearInterval(t); };
  }, [goalId]);

  const onEvents = useCallback((f: (e: CompanyEvent[], initial: boolean) => void) => {
    listeners.current.push(f);
    return () => { listeners.current = listeners.current.filter((x) => x !== f); };
  }, []);
  return { goal, agents, events, error, onEvents };
}

export default function App() {
  const [tab, setTab] = useState<"company" | "trading" | "assistant">("company");
  const [goals, setGoals] = useState<Goal[]>([]);
  const [goalId, setGoalId] = useState<number | null>(null);
  const [showSettings, setShowSettings] = useState(!getToken());
  const [banner, setBanner] = useState<string | null>(null);
  const data = useGoal(goalId);

  const refreshGoals = useCallback(async () => {
    try {
      const gs = await api.goals();
      setGoals(gs);
      setGoalId((cur) => cur ?? gs[0]?.id ?? null);
    } catch (e) { setBanner(errText(e)); }
  }, []);
  useEffect(() => { refreshGoals(); const t = setInterval(refreshGoals, 5000); return () => clearInterval(t); }, [refreshGoals]);

  return (
    <div className="app">
      <header>
        <h1>AI Company</h1>
        <nav>
          <button className={tab === "company" ? "on" : ""} onClick={() => setTab("company")}>Company</button>
          <button className={tab === "trading" ? "on" : ""} onClick={() => setTab("trading")}>Paper trading</button>
          <button className={tab === "assistant" ? "on" : ""} onClick={() => setTab("assistant")}>Assistant</button>
        </nav>
        <div className="spacer" />
        {tab === "company" && (
          <select value={goalId ?? ""} onChange={(e) => setGoalId(Number(e.target.value) || null)}>
            {goals.length === 0 && <option value="">No goals yet</option>}
            {goals.map((g) => <option key={g.id} value={g.id}>#{g.id} {g.title}</option>)}
          </select>
        )}
        <button onClick={() => setShowSettings((s) => !s)}>Settings</button>
      </header>
      {showSettings && <Settings onClose={() => setShowSettings(false)} />}
      {banner && <div className="banner" onClick={() => setBanner(null)}>{banner}</div>}
      {tab === "company" ? (
        <Company data={data} onCreated={(id) => { setGoalId(id); refreshGoals(); }} onError={setBanner} />
      ) : tab === "trading" ? (
        <Trading onError={setBanner} />
      ) : (
        <Assistant />
      )}
    </div>
  );
}

function Settings({ onClose }: { onClose: () => void }) {
  const [t, setT] = useState(getToken());
  return (
    <div className="settings">
      <label>Approval token <input type="password" value={t} onChange={(e) => setT(e.target.value)}
        placeholder="APPROVAL_TOKEN from the server's .env" /></label>
      <button onClick={() => { setToken(t); onClose(); }}>Save</button>
      <small>Needed to approve deploys, change budgets and use the assistant. Stored only in this browser.</small>
    </div>
  );
}

function Company({ data, onCreated, onError }: {
  data: ReturnType<typeof useGoal>; onCreated: (id: number) => void; onError: (m: string) => void;
}) {
  const { goal, agents, events, error, onEvents } = data;
  return (
    <main className="company">
      <section className="left">
        <OfficeView onEvents={onEvents} deployed={goal?.status === "deployed"} goalId={goal?.id ?? null} />
        {goal ? <GoalSummary goal={goal} onError={onError} /> : <NewGoal onCreated={onCreated} onError={onError} />}
        {error && <div className="banner">{error}</div>}
        {goal && <TaskBoard goal={goal} />}
      </section>
      <section className="right">
        <Deploys onError={onError} />
        <Budgets agents={agents} onError={onError} />
        <Feed events={events} />
        {goal && <NewGoal onCreated={onCreated} onError={onError} compact />}
      </section>
    </main>
  );
}

export function OfficeView({ onEvents, deployed, goalId }: {
  onEvents: ReturnType<typeof useGoal>["onEvents"]; deployed: boolean; goalId: number | null;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const office = useRef<Office | null>(null);
  useEffect(() => {
    office.current = createOffice(ref.current!);
    return () => office.current?.destroy();
  }, []);
  useEffect(() => { office.current?.reset(); }, [goalId]);
  useEffect(() => onEvents((evs, initial) => {
    // On first load show only the latest event instead of replaying history.
    const list = initial ? evs.filter((e) => e.kind !== "llm_call").slice(-1) : evs;
    list.forEach((e, i) => setTimeout(() => office.current?.apply(e), i * 700));
  }), [onEvents]);
  useEffect(() => {
    if (deployed) office.current?.apply({ id: 0, task_id: null, actor: "human", kind: "deploy_approved",
      message: "Shipped", data: {}, created_at: "" });
  }, [deployed]);
  return <canvas ref={ref} className="office" aria-label="Animated office showing the agents at work" />;
}

function GoalSummary({ goal, onError }: { goal: Goal; onError: (m: string) => void }) {
  const canRun = ["failed", "deploy_rejected"].includes(goal.status);
  return (
    <div className="card goal">
      <div className="row">
        <h2>{goal.title}</h2>
        <span className={`pill ${goal.status}`}>{goal.status.replaceAll("_", " ")}</span>
        {canRun && <button onClick={() => api.runGoal(goal.id).catch((e) => onError(errText(e)))}>Resume</button>}
        <a href={`/preview/goal-${goal.id}/`} target="_blank" rel="noreferrer">Preview ↗</a>
      </div>
      {goal.error && <p className="err">{goal.error}</p>}
      {goal.plan_summary && <p>{goal.plan_summary}</p>}
    </div>
  );
}

function TaskBoard({ goal }: { goal: Goal }) {
  return (
    <div className="board">
      {COLUMNS.map((c) => {
        const tasks = goal.tasks.filter((t) => t.status === c.status);
        if (c.status === "failed" && tasks.length === 0) return null;
        return (
          <div key={c.status} className="col">
            <h3>{c.label} <span>{tasks.length}</span></h3>
            {tasks.map((t) => (
              <details key={t.id} className="task">
                <summary>#{t.position} {t.title}{t.attempts > 1 && <em> · try {t.attempts}</em>}</summary>
                <p>{t.description}</p>
                <ul>{t.acceptance_criteria.map((a, i) => <li key={i}>{a}</li>)}</ul>
                {t.last_feedback && <pre className="feedback">{t.last_feedback}</pre>}
                {t.files_changed.length > 0 && <small>{t.files_changed.join(", ")}</small>}
              </details>
            ))}
          </div>
        );
      })}
    </div>
  );
}

function Budgets({ agents, onError }: { agents: AgentInfo[]; onError: (m: string) => void }) {
  if (!agents.length) return null;
  const raise = async (a: AgentInfo) => {
    const v = prompt(`New token budget for ${a.role.toUpperCase()}`, String(a.token_budget));
    if (!v || Number.isNaN(Number(v))) return;
    try { await api.setBudget(a.id, Number(v)); } catch (e) { onError(errText(e)); }
  };
  return (
    <div className="card">
      <h2>Token budgets</h2>
      {agents.map((a) => {
        const pct = Math.min(100, (a.tokens_used / Math.max(1, a.token_budget)) * 100);
        return (
          <div key={a.id} className="budget" title={`${a.model} · ${a.calls} calls`}>
            <span style={{ color: ROLE_COLOR[a.role] }}>{a.role.toUpperCase()}</span>
            <div className="bar"><div style={{ width: `${pct}%`, background: pct > 85 ? "#ff7b72" : ROLE_COLOR[a.role] }} /></div>
            <button className="link" onClick={() => raise(a)}>{a.tokens_used.toLocaleString()} / {a.token_budget.toLocaleString()}</button>
          </div>
        );
      })}
    </div>
  );
}

function Deploys({ onError }: { onError: (m: string) => void }) {
  const [deploys, setDeploys] = useState<Deploy[]>([]);
  const [busy, setBusy] = useState<number | null>(null);
  const load = useCallback(() => api.deploys().then(setDeploys).catch(() => {}), []);
  useEffect(() => { load(); const t = setInterval(load, POLL_MS * 2); return () => clearInterval(t); }, [load]);
  const pending = deploys.filter((d) => d.status === "pending");
  const decide = async (d: Deploy, approve: boolean) => {
    const reviewer = localStorage.getItem("aico.reviewer") || prompt("Your name (recorded on the decision)") || "";
    if (!reviewer) return;
    localStorage.setItem("aico.reviewer", reviewer);
    const note = approve ? "" : prompt("Why reject? (optional)") ?? "";
    setBusy(d.id);
    try { await api.decide(d.id, approve, reviewer, note); await load(); }
    catch (e) { onError(errText(e)); }
    finally { setBusy(null); }
  };
  return (
    <div className={`card ${pending.length ? "attention" : ""}`}>
      <h2>Deploy approvals {pending.length > 0 && <span className="count">{pending.length}</span>}</h2>
      {pending.length === 0 && <p className="muted">Nothing waiting on you.</p>}
      {pending.map((d) => (
        <div key={d.id} className="deploy">
          <div><b>Goal #{d.goal_id}</b> · deploy #{d.id} · <a href={d.preview_url} target="_blank" rel="noreferrer">preview ↗</a></div>
          <p>{d.summary.split("\n")[0]}</p>
          <div className="row">
            <button className="approve" disabled={busy === d.id} onClick={() => decide(d, true)}>Approve deploy</button>
            <button className="reject" disabled={busy === d.id} onClick={() => decide(d, false)}>Reject</button>
          </div>
        </div>
      ))}
    </div>
  );
}

export function Feed({ events }: { events: CompanyEvent[] }) {
  const visible = events.filter((e) => e.kind !== "llm_call").slice(-60).reverse();
  return (
    <div className="card feed">
      <h2>Activity</h2>
      {visible.length === 0 && <p className="muted">No activity yet.</p>}
      <ol>
        {visible.map((e) => (
          <li key={e.id}>
            <b style={{ color: ROLE_COLOR[e.actor] ?? "#fff" }}>{e.actor}</b>
            <span className="kind">{e.kind.replaceAll("_", " ")}</span>
            <div>{e.message.split("\n")[0]}</div>
          </li>
        ))}
      </ol>
    </div>
  );
}

function NewGoal({ onCreated, onError, compact }: {
  onCreated: (id: number) => void; onError: (m: string) => void; compact?: boolean;
}) {
  const [title, setTitle] = useState("");
  const [desc, setDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (f: () => Promise<Goal>) => {
    setBusy(true);
    try { const g = await f(); setTitle(""); setDesc(""); onCreated(g.id); }
    catch (e) { onError(errText(e)); }
    finally { setBusy(false); }
  };
  return (
    <div className="card">
      <h2>{compact ? "New goal" : "Give the company its first goal"}</h2>
      <input placeholder="Title" value={title} onChange={(e) => setTitle(e.target.value)} />
      <textarea placeholder="What should they build?" rows={compact ? 3 : 5} value={desc} onChange={(e) => setDesc(e.target.value)} />
      <div className="row">
        <button disabled={busy || !title || !desc} onClick={() => run(() => api.createGoal(title, desc))}>Start</button>
        {!compact && <button disabled={busy} onClick={() => run(api.officeDemo)}>Build our animated office</button>}
      </div>
    </div>
  );
}

interface Line { who: "you" | "assistant" | "error"; text: string; tools?: string[] }

function Assistant() {
  const [conv, setConv] = useState<number | null>(() => Number(localStorage.getItem("aico.conv")) || null);
  const [lines, setLines] = useState<Line[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [usage, setUsage] = useState<ChatResult | null>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [lines]);

  const send = async () => {
    const msg = text.trim();
    if (!msg) return;
    setText(""); setBusy(true); setLines((l) => [...l, { who: "you", text: msg }]);
    try {
      let id = conv;
      if (id == null) { id = (await api.newChat()).id; setConv(id); localStorage.setItem("aico.conv", String(id)); }
      const r = await api.chat(id, msg);
      setUsage(r);
      setLines((l) => [...l, { who: "assistant", text: r.reply, tools: r.tools_used.map((t) => t.tool) }]);
    } catch (e) {
      setLines((l) => [...l, { who: "error", text: errText(e) }]);
    } finally { setBusy(false); }
  };
  const fresh = () => { setConv(null); localStorage.removeItem("aico.conv"); setLines([]); setUsage(null); };

  return (
    <main className="assistant-page">
      <div className="chat">
        {lines.length === 0 && (
          <p className="muted">Ask anything: questions, research, writing, your to-dos, or "build me…" to hand work to the company.</p>
        )}
        {lines.map((l, i) => (
          <div key={i} className={`msg ${l.who}`}>
            {l.tools && l.tools.length > 0 && <small>used {l.tools.join(", ")}</small>}
            <div>{l.text}</div>
          </div>
        ))}
        {busy && <div className="msg assistant typing">…</div>}
        <div ref={end} />
      </div>
      <div className="composer">
        <textarea rows={2} value={text} placeholder="Message your assistant"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (!busy) send(); } }} />
        <button disabled={busy || !text.trim()} onClick={send}>Send</button>
        <button className="link" onClick={fresh}>New chat</button>
        {usage && <small className="muted">{usage.tokens_used.toLocaleString()} / {usage.token_budget.toLocaleString()} tokens</small>}
      </div>
    </main>
  );
}
