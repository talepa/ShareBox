const FLOWS = {
  owner: [
    "Add a provider key on the Keys page",
    "Approve a request, or create an invite link with limits",
    "Watch spending; pause, extend or revoke any time",
  ],
  guest: [
    "Ask an owner, or open the invite link they sent you",
    "Get your ShareBox key — it's shown once",
    "Paste it into Claude Code, Cursor, Codex or another tool, or use the web chat",
  ],
};

export default function HowStrip({ who }: { who: "owner" | "guest" }) {
  return (
    <ol className="howstrip" aria-label="How this works">
      {FLOWS[who].map((s) => <li key={s}>{s}</li>)}
    </ol>
  );
}
