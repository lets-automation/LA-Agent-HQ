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
