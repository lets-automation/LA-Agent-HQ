import Link from "next/link";
import { buttonVariants } from "@/components/ui/button";

export const metadata = { title: "Page not found" };

/** Unknown address (old link, typo). */
export default function NotFound() {
  return (
    <main className="flex min-h-full flex-col items-center justify-center px-6 py-16 text-center">
      <p className="text-sm font-medium text-muted-foreground">404</p>
      <h1 className="mt-2 text-2xl font-semibold tracking-tight">This page doesn&rsquo;t exist</h1>
      <p className="mt-2 max-w-md text-sm text-muted-foreground">The link may be old, or the item was deleted.</p>
      <Link href="/" className={`${buttonVariants()} mt-6`}>
        Go to chat
      </Link>
    </main>
  );
}
