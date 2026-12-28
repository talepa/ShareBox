import Link from "next/link";

export default function Home() {
  return (
    <>
      <header className="bar">
        <div className="wrap">
          <Link href="/" className="brand"><span>Share</span>Box</Link>
          <nav>
            <Link href="/login">Sign in</Link>
          </nav>
        </div>
      </header>
      <main className="wrap hero">
        <h1>Lend AI credit, not your API key</h1>
        <p className="lead">
          Give a friend a capped, time-limited budget on your OpenAI, Anthropic or Google key. They
          paste a ShareBox key into Claude Code, Cursor or Codex; access stops when the money or
          time runs out, and you can revoke it any time.
        </p>
        <div className="cta">
          <Link href="/signup" className="btn solid">Create an account</Link>
          <Link href="/login" className="btn">Sign in</Link>
        </div>
      </main>
    </>
  );
}
