"use client";

/** Last-resort error page when the root layout itself fails. Renders its own document (no app styles load here). */
export default function GlobalError({ retry }: { error: unknown; retry: () => void }) {
  return (
    <html lang="en">
      <body style={{ margin: 0, fontFamily: "system-ui, sans-serif", display: "grid", placeItems: "center", minHeight: "100vh", background: "#fff", color: "#111" }}>
        <title>Something went wrong · LA Agent HQ</title>
        <div style={{ textAlign: "center", padding: 24, maxWidth: 420 }} role="alert">
          <h1 style={{ fontSize: 20, margin: "0 0 8px" }}>LA Agent HQ couldn&rsquo;t load</h1>
          <p style={{ fontSize: 14, color: "#555", margin: "0 0 20px" }}>Your data is safe. Try again in a moment.</p>
          <button type="button" onClick={() => retry()} style={{ padding: "8px 16px", borderRadius: 8, border: "1px solid #ccc", background: "#111", color: "#fff", cursor: "pointer" }}>
            Try again
          </button>
        </div>
      </body>
    </html>
  );
}
