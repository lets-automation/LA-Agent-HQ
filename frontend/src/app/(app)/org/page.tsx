"use client";

import { usePageTitle } from "@/hooks/use-page-title";
import { useCallback, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Crown } from "lucide-react";
import { toast } from "sonner";
import { AgentStatusBadge } from "@/components/agents/agent-status";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgents } from "@/hooks/use-agents";
import { useMe } from "@/hooks/use-me";
import { api, ApiError } from "@/lib/api";
import type { Agent } from "@/lib/types";
import { cn } from "@/lib/utils";

const NODE_W = 220;
const NODE_H = 84;
const GAP_X = 28;
const GAP_Y = 70;
const BOARD = "board";

type AgentNodeData = { agent: Agent; dropTarget: boolean };
type BoardNodeData = { dropTarget: boolean };

function AgentNode({ data }: NodeProps<Node<AgentNodeData>>) {
  const a = data.agent;
  return (
    <div
      className={cn(
        "w-[220px] rounded-2xl border bg-card px-3 py-2.5 shadow-sm transition-shadow",
        data.dropTarget && "ring-2 ring-primary",
        a.status === "paused" && "opacity-70",
      )}
    >
      <Handle type="target" position={Position.Top} className="!bg-border" />
      <div className="flex items-center gap-2.5">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-muted text-lg">{a.avatar}</span>
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{a.name}</p>
          <p className="truncate text-xs text-muted-foreground">{a.title}</p>
        </div>
      </div>
      <AgentStatusBadge agent={a} className="mt-2" />
      <Handle type="source" position={Position.Bottom} className="!bg-border" />
    </div>
  );
}

function BoardNode({ data }: NodeProps<Node<BoardNodeData>>) {
  return (
    <div className={cn("flex w-[220px] items-center gap-2.5 rounded-2xl border-2 border-dashed bg-background px-3 py-4", data.dropTarget && "ring-2 ring-primary")}>
      <span className="flex size-9 items-center justify-center rounded-xl bg-primary text-primary-foreground">
        <Crown className="size-4" />
      </span>
      <div>
        <p className="text-sm font-medium">The Board</p>
        <p className="text-xs text-muted-foreground">You and your staff</p>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bg-border" />
    </div>
  );
}

const nodeTypes = { agent: AgentNode, board: BoardNode };

/** Tidy top-down tree: each subtree gets the width of its leaves; parents centre over their children. */
function layout(agents: Agent[]): { nodes: Node[]; edges: Edge[] } {
  const children = new Map<string, Agent[]>();
  for (const a of agents) {
    const parent = a.manager_id !== null && agents.some((x) => x.id === a.manager_id) ? String(a.manager_id) : BOARD;
    children.set(parent, [...(children.get(parent) ?? []), a]);
  }
  const nodes: Node[] = [];
  const edges: Edge[] = [];
  const place = (id: string, depth: number, left: number): number => {
    const kids = children.get(id) ?? [];
    let width = 0;
    kids.forEach((k, i) => {
      width += (i ? GAP_X : 0) + place(String(k.id), depth + 1, left + width + (i ? GAP_X : 0));
      edges.push({ id: `${id}-${k.id}`, source: id, target: String(k.id), type: "smoothstep" });
    });
    width = Math.max(width, NODE_W);
    const x = left + width / 2 - NODE_W / 2;
    const agent = agents.find((a) => String(a.id) === id);
    nodes.push(
      agent
        ? { id, type: "agent", position: { x, y: depth * (NODE_H + GAP_Y) }, data: { agent, dropTarget: false } }
        : { id, type: "board", position: { x, y: 0 }, data: { dropTarget: false }, draggable: false },
    );
    return width;
  };
  place(BOARD, 0, 0);
  return { nodes, edges };
}

function OrgChart({ agents, onChanged }: { agents: Agent[]; onChanged: () => Promise<unknown> }) {
  const me = useMe();
  const router = useRouter();
  const { resolvedTheme } = useTheme();
  const { getIntersectingNodes } = useReactFlow();
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const dropTarget = useRef<string | null>(null);
  const canEdit = me.role === "admin";

  // Re-layout whenever the agent list changes (also snaps a cancelled drag back).
  const [laidOut, setLaidOut] = useState<Agent[] | null>(null);
  if (agents !== laidOut) {
    const l = layout(agents);
    setLaidOut(agents);
    setNodes(l.nodes);
    setEdges(l.edges);
  }

  const highlight = (target: string | null) => {
    if (dropTarget.current === target) return;
    dropTarget.current = target;
    setNodes((ns) => ns.map((n) => ({ ...n, data: { ...n.data, dropTarget: n.id === target } })));
  };

  const findTarget = useCallback(
    (node: Node) => getIntersectingNodes(node).find((n) => n.id !== node.id)?.id ?? null,
    [getIntersectingNodes],
  );

  async function reparent(agentId: string, target: string) {
    const agent = agents.find((a) => String(a.id) === agentId);
    const managerId = target === BOARD ? null : Number(target);
    if (!agent || agent.manager_id === managerId) return;
    const targetName = target === BOARD ? "the Board" : agents.find((a) => String(a.id) === target)?.name;
    try {
      await api(`/api/agents/${agentId}`, { method: "PATCH", body: JSON.stringify({ manager_id: managerId }) });
      toast.success(`${agent.name} now reports to ${targetName}.`);
      await onChanged();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't change the manager.");
    }
  }

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      onNodesChange={onNodesChange}
      nodeTypes={nodeTypes}
      colorMode={resolvedTheme === "dark" ? "dark" : "light"}
      fitView
      fitViewOptions={{ padding: 0.15, minZoom: 0.65, maxZoom: 1 }}
      minZoom={0.3}
      nodesDraggable={canEdit}
      nodesConnectable={false}
      proOptions={{ hideAttribution: true }}
      onNodeClick={(_, n) => n.type === "agent" && router.push(`/agents/${n.id}`)}
      onNodeDrag={(_, n) => highlight(findTarget(n))}
      onNodeDragStop={(_, n) => {
        const target = findTarget(n);
        highlight(null);
        const l = layout(agents); // snap back; a successful move re-lays out from fresh data
        setNodes(l.nodes);
        if (target) void reparent(n.id, target);
      }}
    >
      <Background gap={24} size={1} />
      <Controls showInteractive={false} />
    </ReactFlow>
  );
}

export default function OrgPage() {
  usePageTitle("Org chart");
  const me = useMe();
  const { data: agents, error, mutate } = useAgents();
  return (
    <div className="flex h-full flex-col">
      <div className="px-4 pt-6 md:px-8 md:pt-10">
        <h1 className="text-2xl font-semibold tracking-tight">Org chart</h1>
        <p className="text-sm text-muted-foreground">
          {me.role === "admin" ? "Drag an agent onto another to change who it reports to. Click to open its profile." : "Click an agent to open its profile."}
        </p>
      </div>
      <div className="m-4 min-h-[420px] flex-1 overflow-hidden rounded-2xl border md:m-8">
        {error ? (
          <p className="p-6 text-sm text-destructive">{error instanceof ApiError ? error.message : "Couldn't load the org chart."}</p>
        ) : !agents ? (
          <Skeleton className="h-full w-full" />
        ) : (
          <ReactFlowProvider>
            <OrgChart agents={agents} onChanged={() => mutate()} />
          </ReactFlowProvider>
        )}
      </div>
    </div>
  );
}
