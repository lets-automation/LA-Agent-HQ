/** Shapes returned by the FastAPI backend. */

export type Conversation = {
  id: number;
  title: string;
  agent_id: number;
  agent_name: string;
  agent_avatar: string;
  updated_at: string;
  project_id?: number | null;
  pinned?: boolean;
  archived?: boolean;
};

export type ProjectColor = "" | "blue" | "green" | "amber" | "red" | "violet";
export type ChatProject = {
  id: number;
  name: string;
  emoji: string;
  color: ProjectColor;
  instructions: string;
  default_agent_id: number | null;
  default_agent_name: string | null;
  position: number;
  chats: number;
  created_at: string | null;
};
export type ChatProjectDetail = ChatProject & { conversations: Conversation[] };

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
  feedback?: 1 | -1 | null;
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
  heartbeat_checklist?: string;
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
  heartbeat_checklist?: string;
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

export type ToolInfo = { name: string; description: string; side_effect: "read" | "write" | "external" | "app" };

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
  kind: "markdown" | "file" | "link" | "dataset" | "slides";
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
  /** Someone else's private chat: shown, but its content isn't. */
  private?: boolean;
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
  status: "pending" | "executing" | "rejected" | "executed" | "failed";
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
  llm_backend: string;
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
  last_inbound_at?: string | null;
  followup_step?: number;
  next_followup_at?: string | null;
};
export type LeadMessageRow = { id: number; channel: "whatsapp" | "email"; direction: "in" | "out"; body: string; approval_id: number | null; created_at: string | null };
export type FollowupSettings = {
  enabled: boolean;
  delays_hours: number[];
  agent_id: number | null;
  inbound?: { generic: boolean; meta: boolean; cloud_send: boolean; webhook_send: boolean; template: string | null };
};
export type TelegramStatus = { configured: boolean; bot: string | null; linked: boolean; username: string | null };
export type RoutineRow = {
  id: number;
  name: string;
  instruction: string;
  agent_id: number | null;
  agent_name: string | null;
  cron: string | null;
  enabled: boolean;
  skip_if_open: boolean;
  priority: "low" | "medium" | "high" | "urgent";
  goal_id: number | null;
  webhook: boolean;
  webhook_path: string | null;
  last_fired_at: string | null;
  runs: number;
  last_status: string | null;
  last_task_id: number | null;
  created_at: string | null;
};
export type RoutineRun = { id: number; title: string; status: string; result_summary: string; created_at: string | null; updated_at: string | null };

export type LeadList = { leads: LeadRow[]; counts: Record<LeadStatus, number>; industries: string[]; cities: string[] };

export type EngineId = "api" | "claude-cli" | "codex-cli";
export type EngineTier = "chief" | "worker" | "cheap";
export type EngineModel = { id: string; name: string; description: string; resolved?: string | null };
export type EngineLimitWindow = { key: string; label: string; used_percent: number; resets_at: string | null };
export type EngineLimits = { status?: string | null; windows: EngineLimitWindow[]; plan?: string | null; credits?: string | null; updated_at?: string | null };
export type EngineLogin = {
  engine: EngineId;
  state: "starting" | "waiting" | "verifying" | "done" | "failed" | "cancelled" | "none";
  url?: string | null;
  user_code?: string | null;
  error?: string | null;
  expires_in?: number;
};
export type CliEngineStatus = {
  installed: boolean;
  logged_in: boolean;
  account: { email: string | null; plan: string | null; org?: string | null } | null;
  models: EngineModel[];
  unavailable_models: EngineModel[];
  limits: EngineLimits | null;
  login: EngineLogin | null;
  tier_models: Partial<Record<EngineTier, string>>;
  error?: string;
};
export type EnginesOverview = {
  active: EngineId;
  env_default: string;
  agent_models: Record<EngineTier, string>;
  guard: GuardSettings;
  client?: boolean;
  key_env?: string | null;
  engines: { api: { configured: boolean }; "claude-cli": CliEngineStatus; "codex-cli": CliEngineStatus };
};

export type AlertRow = {
  id: number;
  kind: string;
  level: "info" | "warning" | "critical";
  title: string;
  body: string;
  link: string | null;
  created_at: string | null;
  read: boolean;
};
export type PlanGuard = {
  active: EngineId;
  engine: EngineId;
  level: "ok" | "warning" | "hold" | "fallback" | "limited";
  used_percent: number;
  window: string | null;
  resets_at: string | null;
  resets_local: string | null;
  active_name: string;
  engine_name: string;
};
export type GuardSettings = { fallback: EngineId[]; warn_percent: number; hold_percent: number; switch_percent: number };
export type AgentRevisionRow = {
  id: number;
  version: number;
  changed_by: string;
  reason: string;
  changes: Record<string, { old: unknown; new: unknown }>;
  created_at: string | null;
};

export type McpPolicy = "allow" | "ask" | "off";
export type McpServerRow = {
  id: number;
  slug: string;
  label: string;
  transport: "http" | "stdio";
  url: string | null;
  command: string | null;
  args: string[];
  headers: Record<string, string>;
  env: Record<string, string>;
  enabled: boolean;
  tools: { name: string; description: string; read_only: boolean; destructive: boolean; policy: McpPolicy }[];
  last_error: string | null;
  refreshed_at: string | null;
  agent_tool: string;
  /** Sign-in the server publishes (OAuth); empty when it needs none. */
  auth?: { type?: "oauth"; issuer?: string; provider?: string; scopes?: string[]; account?: string | null };
  signin?: "none" | "required" | "token" | "signed_in";
  host?: string | null;
  /** Sign-in button info (never tokens): provider name, whether it can work now, who is signed in. */
  oauth?: { provider: string; ready: boolean; why: string; account: string | null; redirect_uri: string } | null;
};
export type McpServerDetail = McpServerRow & { agents: { id: number; name: string; avatar: string; has_access: boolean }[] };
export type SkillTestInput = { name: string; input: string };
export type SkillResult = { name: string; output: string; error: string | null; at: string; agent: string | null };
export type SkillRow = {
  id: number;
  name: string;
  description: string;
  version: number;
  archived: boolean;
  company_wide?: boolean;
  agents: { id: number; name: string }[];
  updated_at: string | null;
  instructions?: string;
  test_inputs?: SkillTestInput[];
  last_results?: SkillResult[];
  versions?: { version: number; note: string; changed_by: string; created_at: string | null }[];
};
export type EvalRunRow = {
  id: number;
  case_id: number;
  agent_version: number | null;
  status: "running" | "done" | "error";
  output: string;
  score: number | null;
  passed: boolean | null;
  notes: string;
  error: string | null;
  cost_usd: number;
  created_at: string | null;
};
export type EvalCaseRow = { id: number; name: string; prompt: string; criteria: string; created_by: string; created_at: string | null; runs: EvalRunRow[] };

export type CompanyRow = {
  id: number;
  name: string;
  mission: string;
  primary: boolean;
  current: boolean;
  paused: boolean;
  agents: number;
  key_env: string | null;
  key_set: boolean;
};

export type MissionStep = {
  n: number;
  task_id: number;
  title: string;
  state: "waiting" | "waiting_hire" | "todo" | "in_progress" | "review" | "reviewing" | "fixing" | "done" | "blocked" | "backlog";
  agent: { id: number; name: string; avatar: string } | null;
  depends_on: number[];
  waiting_hire_id: number | null;
  result: string;
  review?: { attempts: number; last: string; ok?: boolean } | null;
};
export type MissionRow = {
  id: number;
  title: string;
  brief: string;
  status: "running" | "synthesizing" | "done" | "cancelled";
  conversation_id: number | null;
  lead: { id: number; name: string; avatar: string } | null;
  final_output: string;
  progress: { done: number; total: number };
  steps: MissionStep[];
  created_at: string | null;
  finished_at: string | null;
};

export type AttentionData = {
  total: number;
  failed_runs: { id: number; agent: string | null; agent_id: number; trigger: string; task_id: number | null; attempt: number; error: string; at: string | null }[];
  retrying: { id: number; agent: string | null; attempt: number; retry_at: string | null; error: string }[];
  stuck_runs: { id: number; agent: string | null; trigger: string; queued_at: string | null }[];
  blocked_tasks: { id: number; title: string; agent: string | null; reason: string }[];
  failed_approvals: { id: number; preview: string; result: string }[];
  failed_docs: { id: number; title: string; error: string }[];
};

/** GET /api/today — the home page. */
export type TodayState = "working" | "needs_you" | "failed" | "paused" | "idle";
export type TodayData = {
  now: string;
  timezone: string;
  paused: boolean;
  counts: { needs_you: number; working: number; delivered: number };
  needs_you: {
    approvals: Approval[];
    approvals_total: number;
    hires: Hire[];
    hires_total: number;
    review: { id: number; title: string; agent_id: number | null; agent_name: string | null; agent_avatar: string | null; updated_at: string | null }[];
    review_total: number;
    questions: {
      message_id: number;
      conversation_id: number;
      question: string;
      agent_id: number | null;
      agent_name: string | null;
      agent_avatar: string | null;
      created_at: string | null;
    }[];
    problems: AttentionData;
  };
  working: {
    run_id: number;
    status: "running" | "queued";
    agent_id: number;
    agent_name: string | null;
    agent_avatar: string | null;
    label: string;
    trigger: string;
    task_id: number | null;
    conversation_id: number | null;
    steps: number;
    started_at: string | null;
    queued_at: string | null;
  }[];
  later: { at: string; label: string; kind: "duty" | "checklist" | "routine"; agent_id: number | null; agent_name: string | null; agent_avatar: string | null }[];
  delivered: (Deliverable & { task_status: TaskStatus | null })[];
  team: { id: number; name: string; title: string; avatar: string; is_chief: boolean; state: TodayState; doing: string | null; waiting_on_you: number; next_at: string | null }[];
  spend: { spent: number; limit: number; engine: string };
};

export type WatcherRow = {
  id: number;
  name: string;
  url: string;
  every_minutes: number;
  condition: "change" | "contains" | "missing";
  keyword: string;
  action: "alert" | "task";
  agent_id: number | null;
  agent_name: string | null;
  instruction: string;
  enabled: boolean;
  last_checked_at: string | null;
  last_changed_at: string | null;
  last_error: string | null;
  fired: number;
  preview: string;
};
export type ResearchJobRow = {
  id: number;
  question: string;
  status: "planning" | "researching" | "comparing" | "writing" | "done" | "failed";
  conversation_id: number | null;
  angles: { angle: string; status: string; findings: string }[];
  comparison: string;
  deliverable_id: number | null;
  error: string | null;
  created_at: string | null;
  finished_at: string | null;
};
export type ChannelStatus = { configured: boolean; linked: boolean; external_id: string | null };

export type TimelineItem = {
  kind: "model" | "tool";
  label: string;
  start_ms: number;
  ms: number;
  status: string;
  purpose?: string;
  summary?: string;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
};

export type RunTimeline = { run_id: number; status: string; total_ms: number; model_ms: number; tool_ms: number; calls: number; tokens: number; items: TimelineItem[] };

export type UsageStat = { calls: number; tokens: number; cost: number; avg_ms: number };
export type UsageGroupRow = UsageStat & { key: string | number | null; label: string };
export type UsageAnalytics = {
  month: string;
  total: UsageStat;
  person: UsageGroupRow[];
  mission: UsageGroupRow[];
  agent: UsageGroupRow[];
  purpose: UsageGroupRow[];
  engine: UsageGroupRow[];
  by_day: (UsageStat & { date: string })[];
};

export type WorkState = "waiting" | "working" | "delivered" | "done" | "blocked" | "failed";
export type WorkItem = {
  id: string;
  source: "task" | "duty" | "chat";
  ref_id: number;
  title: string;
  asked_by: string;
  asked_at: string | null;
  request: string;
  state: WorkState;
  status: string;
  output: string;
  deliverables: { id: number; title: string; kind: string }[];
  finished_at: string | null;
  attempts: number;
  problem: string | null;
  cost_usd: number;
  mission: string | null;
  priority: string | null;
  chat_title?: string | null;
};
export type AgentWork = {
  summary: {
    total: number;
    by_state: Record<WorkState, number>;
    finished: number;
    open: number;
    problems: number;
    completion_pct: number;
    finished_this_week: number;
    avg_task_hours: number | null;
    by_source: Record<WorkItem["source"], number>;
  };
  items: WorkItem[];
};
