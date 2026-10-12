import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/** Optimistic check only: no session cookie -> go to /login. The API does the real auth. */
export function proxy(request: NextRequest) {
  if (!request.cookies.has("hq_session")) {
    const url = new URL("/login", request.url);
    const next = request.nextUrl.pathname;
    if (next !== "/") url.searchParams.set("next", next);
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  // Everything except the login page, API, health and static assets.
  matcher: ["/((?!login|api|health|_next/static|_next/image|favicon.ico|.*\.(?:png|svg|ico|jpg|webp)$).*)"],
};
