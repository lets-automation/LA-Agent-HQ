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

export type Step = { id: string; tool: string; summary: string; status: "running" | "done" | "error"; input?: string; output?: string };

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

export type Company = { name: string; mission: string; monthly_budget_usd: number; paused: boolean; http_allowlist: string[] };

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
  unread_inbox?: number;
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

export type TaskStatus = "backlog" | "todo" | "in_progress" | "review" | "done" | "blocked";
export type TaskPriority = "low" | "medium" | "high" | "urgent";

export type TaskRow = {
  id: number;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  assignee_id: number | null;
  assignee_name: string | null;
  assignee_avatar: string | null;
  goal_id: number | null;
  goal_title: string | null;
  created_by: string;
  due_at: string | null;
  result_summary: string;
  conversation_id: number | null;
  links: { label: string; url: string }[];
  created_at: string | null;
  updated_at: string | null;
  cost_usd: number;
  comments?: number;
  deliverables?: number;
};

export type GoalLink = { id: number | null; kind: "mission" | "goal" | "project"; title: string };

export type TaskComment = { id: number; body: string; author_type: "agent" | "user"; author: string; avatar: string | null; created_at: string | null };

export type Deliverable = {
  id: number;
  task_id: number | null;
  kind: "markdown" | "file" | "link" | "dataset";
  title: string;
  agent_name: string | null;
  agent_avatar: string | null;
  created_at: string | null;
  preview: string;
  content?: string;
};

export type RunRow = {
  id: number;
  agent_id: number;
  agent_name: string | null;
  agent_avatar: string | null;
  trigger: string;
  status: "queued" | "running" | "succeeded" | "failed" | "skipped";
  task_id: number | null;
  conversation_id: number | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  cost_usd: number;
  summary: string;
  error: string | null;
  steps: number;
  step_list?: Step[];
  note?: string;
};

export type TaskDetail = TaskRow & {
  goal_chain: GoalLink[];
  comment_list: TaskComment[];
  deliverable_list: Deliverable[];
  run_list: RunRow[];
};

export type Goal = {
  id: number;
  parent_id: number | null;
  kind: "goal" | "project";
  title: string;
  description: string;
  status: "active" | "done" | "dropped";
  owner: string | null;
  open_tasks: number;
  done_tasks: number;
};

export type Approval = {
  id: number;
  action_type: string;
  status: "pending" | "rejected" | "executed" | "failed";
  preview: string;
  payload: Record<string, unknown>;
  agent_id: number | null;
  agent_name: string | null;
  agent_avatar: string | null;
  task_id: number | null;
  conversation_id: number | null;
  comment: string;
  result: string;
  created_at: string | null;
  decided_at: string | null;
};

export type SystemInfo = {
  models: { chief: string; worker: string; cheap: string };
  limits: Record<string, number>;
  auto_approve_hires: boolean;
  run_mode: string;
  timezone: string;
  integrations: Record<string, boolean>;
};

export type UserRow = { id: number; name: string; email: string; role: "admin" | "staff"; active: boolean; created_at: string | null };

export type ActivityEvent = {
  type: string;
  ts: string;
  run_id?: number;
  agent_id?: number;
  agent?: string;
  trigger?: string;
  task_id?: number | null;
  summary?: string;
  status?: string;
  tool?: string;
  error?: string | null;
  cost_usd?: number;
  approval_id?: number;
  action_type?: string;
  preview?: string;
  card?: Card;
};

export type LeadStatus = "new" | "drafted" | "contacted" | "replied" | "meeting" | "proposal_sent" | "won" | "lost";

export type LeadRow = {
  id: number;
  company: string;
  industry: string | null;
  city: string | null;
  website: string | null;
  phone: string | null;
  email: string | null;
  source_url: string | null;
  fit_score: number | null;
  fit_reason: string | null;
  notes: string | null;
  status: LeadStatus;
  created_by: string;
  owner_user_id: number | null;
  created_at: string | null;
  updated_at: string | null;
  last_contacted_at: string | null;
};

export type LeadList = { leads: LeadRow[]; counts: Record<LeadStatus, number>; industries: string[]; cities: string[] };
