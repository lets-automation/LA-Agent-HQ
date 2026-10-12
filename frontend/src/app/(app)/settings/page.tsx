import type { Metadata } from "next";
import { Settings } from "lucide-react";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Settings" };

export default function Page() {
  return <EmptyState icon={Settings} title="Settings" phase="a later phase" description="Company mission, budgets, hiring rules, limits and the company-wide pause switch." />;
}
