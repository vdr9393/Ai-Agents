// Thin typed client for the FastAPI backend.
export type TaskStatus = "todo" | "in_progress" | "in_code_review" | "in_review" | "awaiting_ceo" | "done" | "failed";

export interface Task {
  id: number; goal_id: number; position: number; title: string; description: string;
  acceptance_criteria: string[]; assignee_role: string; status: TaskStatus; attempts: number;
  last_feedback: string | null; files_changed: string[];
}
export interface Goal {
  id: number; title: string; description: string; status: string; plan_summary: string | null;
  error: string | null; created_at: string; spec: Record<string, unknown> | null;
  architecture: Record<string, unknown> | null; tasks: Task[];
}
export interface AgentInfo {
  id: number; role: string; model: string; token_budget: number; tokens_used: number;
  tokens_remaining: number; calls: number;
}
export interface CompanyEvent {
  id: number; task_id: number | null; actor: string; kind: string; message: string;
  data: Record<string, unknown>; created_at: string;
}
export interface Deploy {
  id: number; goal_id: number; status: "pending" | "approved" | "rejected"; summary: string;
  reviewer: string | null; reviewer_note: string | null; artifact_path: string | null;
  preview_url: string; created_at: string;
}
export interface ChatResult {
  conversation_id: number; reply: string; tools_used: { tool: string; input: unknown }[];
  tokens_used: number; token_budget: number;
}

const TOKEN_KEY = "aico.approvalToken";
export const getToken = () => localStorage.getItem(TOKEN_KEY) ?? "";
export const setToken = (t: string) => localStorage.setItem(TOKEN_KEY, t);

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "content-type": "application/json" };
  const token = getToken();
  if (token) headers["X-Approval-Token"] = token;
  const res = await fetch(path, { ...init, headers: { ...headers, ...(init.headers as object) } });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail ?? detail; } catch { /* not json */ }
    throw new ApiError(res.status, typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

const post = <T>(path: string, body?: unknown) =>
  req<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  goals: () => req<Goal[]>("/goals"),
  goal: (id: number) => req<Goal>(`/goals/${id}`),
  createGoal: (title: string, description: string) => post<Goal>("/goals", { title, description, autostart: true }),
  officeDemo: () => post<Goal>("/demo/office"),
  runGoal: (id: number) => post<{ started: number }>(`/goals/${id}/run`),
  events: (id: number, afterId: number) => req<CompanyEvent[]>(`/goals/${id}/events?after_id=${afterId}`),
  agents: (id: number) => req<AgentInfo[]>(`/goals/${id}/agents`),
  setBudget: (agentId: number, token_budget: number) =>
    req<AgentInfo>(`/agents/${agentId}`, { method: "PATCH", body: JSON.stringify({ token_budget }) }),
  deploys: () => req<Deploy[]>("/deploys"),
  decide: (id: number, approve: boolean, reviewer: string, note: string) =>
    post<Deploy>(`/deploys/${id}/${approve ? "approve" : "reject"}`, { reviewer, note: note || null }),
  newChat: () => post<{ id: number; token_budget: number }>("/assistant/conversations"),
  chat: (id: number, text: string) => post<ChatResult>(`/assistant/conversations/${id}/messages`, { text }),
};

// ---------- paper trading desk (virtual money) ----------
export interface Metrics {
  starting_cash: number; equity: number; pnl: number; return_pct: number; max_drawdown_pct: number;
  trades: number; win_rate_pct: number; profit_factor: number | null; fees_paid: number;
  exposure_pct: number; bars: number;
  open_position: { qty: number; entry: number; stop: number; target: number } | null;
}
export interface Trade {
  side: "buy" | "sell"; ts: number; price: number; qty: number; value: number; why: string;
  symbol: string; pnl?: number; pnl_pct?: number;
}
export interface StrategyResult {
  strategy_id: number; name: string; symbol: string; kind: string; params: Record<string, number>;
  risk: Record<string, number | boolean>; rationale: string; train: Metrics; test: Metrics;
  baseline_test: Metrics; gate_failures: string[]; test_equity?: [number, number][]; test_trades?: Trade[];
}
export interface Round {
  round: number; market_view: string; results: StrategyResult[];
  review: { summary: string; warnings_for_owner: string[];
    verdicts: { strategy_id: number; approved: boolean; concerns: string[] }[] };
}
export interface TradingRun {
  id: number; goal_id: number; status: string; starting_cash: number; symbols: string[]; days: number;
  mandate: string; data_sources: Record<string, string>; error: string | null; created_at: string;
  periods: { train_days?: number; test_days?: number; train?: [string, string]; test?: [string, string] };
  decision: null | { action: string; strategy_id: number; rationale: string; message_to_owner: string;
    chosen: StrategyResult | null };
  live: null | { running: boolean; source: string; symbol: string; error: string | null; metrics: Metrics;
    equity?: [number, number][]; trades?: Trade[] };
  rounds?: Round[];
}

export const trading = {
  runs: () => req<TradingRun[]>("/trading/runs"),
  run: (id: number) => req<TradingRun>(`/trading/runs/${id}`),
  create: (starting_cash: number, symbols: string[], days: number) =>
    post<TradingRun>("/trading/runs", { starting_cash, symbols, days }),
  startLive: (id: number) => post<TradingRun>(`/trading/runs/${id}/live/start`),
  stopLive: (id: number) => post<TradingRun>(`/trading/runs/${id}/live/stop`),
};
