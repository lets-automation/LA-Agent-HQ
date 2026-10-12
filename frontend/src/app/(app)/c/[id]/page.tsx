import { notFound } from "next/navigation";
import { ChatView } from "@/components/chat/chat-view";

export default async function ChatPage({ params }: PageProps<"/c/[id]">) {
  const { id } = await params;
  const conversationId = Number(id);
  if (!Number.isInteger(conversationId) || conversationId <= 0) notFound();
  return <ChatView key={conversationId} conversationId={conversationId} />;
}
