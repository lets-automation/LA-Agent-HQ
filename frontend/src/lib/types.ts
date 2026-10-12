/** Shapes returned by the FastAPI backend. */

export type Conversation = {
  id: number;
  title: string;
  agent_id: number;
  agent_name: string;
  agent_avatar: string;
  updated_at: string;
};

export type Attachment = { id: number; filename: string; mime: string; size: number };

export type Step = { id: string; tool: string; summary: string; status: "running" | "done" | "error" };

/** Inline chat card produced by an agent action (hire proposal, task created, deliverable, approval…). */
export type Card = { kind: string; [key: string]: unknown };

export type ChatMessage = {
  id: number;
  role: "user" | "assistant";
  content: string;
  attachments: Attachment[];
  steps: Step[];
  cards: Card[];
  status: "streaming" | "complete" | "error";
  error: string | null;
  cost_usd: number;
  created_at: string | null;
};

export type ChatEvent =
  | { type: "start"; user_message?: ChatMessage; assistant_message: ChatMessage }
  | { type: "text"; text: string }
  | ({ type: "step" } & Step)
  | { type: "card"; card: Card }
  | { type: "done"; message: ChatMessage }
  | { type: "title"; title: string };

export type BudgetSummary = {
  month: string;
  limit: number;
  spent: number;
  calls: number;
  by_agent: { agent_id: number | null; name: string; avatar: string; cost: number; calls: number; limit: number | null }[];
  by_model: { model: string; cost: number; calls: number; input_tokens: number; output_tokens: number }[];
  by_task: { task_id: number; cost: number; title?: string }[];
  by_day: { date: string; cost: number }[];
};

export type Company = { name: string; mission: string; monthly_budget_usd: number; paused: boolean };

export type AgentStatus = "active" | "paused" | "terminated";

export type Duty = { name: string; cron: string; instruction: string };

export type Agent = {
  id: number;
  name: string;
  title: string;
  avatar: string;
  role_description: string;
  model: string;
  status: AgentStatus;
  is_chief: boolean;
  manager_id: number | null;
  manager_name: string | null;
  heartbeat_cron: string | null;
  duties: Duty[];
  tools: string[];
  monthly_budget_usd: number;
  spent_usd: number;
  last_run_at: string | null;
  created_by: string;
  created_at: string | null;
  reports: number[];
  working?: boolean;
  system_prompt?: string;
  skills?: string[];
};

export type AgentSpec = {
  name: string;
  title: string;
  role_description: string;
  system_prompt: string;
  model: string;
  tools: string[];
  heartbeat_cron: string | null;
  monthly_budget_usd: number;
  manager_id: number | null;
  avatar?: string;
  duties?: Duty[];
};

export type Hire = {
  id: number;
  status: "pending" | "approved" | "rejected";
  reason: string;
  comment: string;
  spec: AgentSpec;
  manager_name: string;
  proposed_by: string;
  agent_id: number | null;
  conversation_id: number | null;
  created_at: string | null;
  decided_at: string | null;
};

export type ToolInfo = { name: string; description: string; side_effect: "read" | "write" | "external" };

export type ModelTier = { tier: "chief" | "worker" | "cheap"; model: string; label: string };

export type ApprovalsSummary = { hires: number; actions: number; total: number };
