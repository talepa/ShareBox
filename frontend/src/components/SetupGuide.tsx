"use client";

import { useEffect, useState } from "react";
import { api, type Meta, type Provider } from "@/lib/api";

type Tool = "claude" | "codex" | "cursor" | "other";
const TOOLS: { id: Tool; label: string }[] = [
  { id: "claude", label: "Claude Code" },
  { id: "codex", label: "Codex CLI" },
  { id: "cursor", label: "Cursor" },
  { id: "other", label: "Other tools" },
];

function CodeBlock({ code, label }: { code: string; label: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {}
  }
  return (
    <div className="code">
      <div className="code-h"><span>{label}</span><button type="button" className="link" onClick={copy}>{copied ? "Copied" : "Copy"}</button></div>
      <pre><code>{code}</code></pre>
    </div>
  );
}

/** Per-tool setup, filled in with the real base URL and (when just issued) the real key. */
export default function SetupGuide({ apiKey, providers }: { apiKey: string | null; providers: Provider[] }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [tool, setTool] = useState<Tool>(providers.includes("anthropic") ? "claude" : "codex");
  useEffect(() => {
    api<Meta>("/meta").then(setMeta).catch(() => undefined);
  }, []);
  if (!meta) return null;

  const key = apiKey ?? "<your sk-share key>";
  const host = meta.gateway_url;
  const v1 = meta.openai_base_url;

  return (
    <div className="guide">
      <div className="tabs" role="tablist" aria-label="Choose your tool">
        {TOOLS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tool === t.id} className={tool === t.id ? "tab on" : "tab"} onClick={() => setTool(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      {!apiKey && <p className="hint">Paste your ShareBox key where it says &lt;your sk-share key&gt;. It was shown once; if you&apos;ve lost it, get a new one.</p>}

      {tool === "claude" && (
        <div role="tabpanel">
          {!providers.includes("anthropic") && <p className="notice"><b>This grant has no Anthropic models.</b> Claude Code needs them.</p>}
          <p>Set two variables, then run <code>claude</code> as usual. The base URL has no <code>/v1</code>: Claude Code adds it.</p>
          <CodeBlock label="macOS / Linux" code={`export ANTHROPIC_BASE_URL=${host}\nexport ANTHROPIC_AUTH_TOKEN=${key}\nclaude`} />
          <CodeBlock label="Windows PowerShell" code={`$env:ANTHROPIC_BASE_URL="${host}"\n$env:ANTHROPIC_AUTH_TOKEN="${key}"\nclaude`} />
          <p className="hint">Already in a session? Exit, set these, and run <code>claude --continue</code> to pick up where you left off.</p>
        </div>
      )}

      {tool === "codex" && (
        <div role="tabpanel">
          {!providers.includes("openai") && <p className="notice"><b>This grant has no OpenAI models.</b> Codex talks to ShareBox in OpenAI&apos;s Responses format, which ShareBox serves for OpenAI models only.</p>}
          <p>Add a provider to <code>~/.codex/config.toml</code> (your user config, not a project one):</p>
          <CodeBlock label="~/.codex/config.toml" code={`model = "gpt-6.2-sol"\nmodel_provider = "sharebox"\n\n[model_providers.sharebox]\nname = "ShareBox"\nbase_url = "${v1}"\nenv_key = "SHAREBOX_API_KEY"\nwire_api = "responses"`} />
          <CodeBlock label="macOS / Linux" code={`export SHAREBOX_API_KEY=${key}\ncodex`} />
          <CodeBlock label="Windows PowerShell" code={`$env:SHAREBOX_API_KEY="${key}"\ncodex`} />
        </div>
      )}

      {tool === "cursor" && (
        <div role="tabpanel">
          <ol className="steps">
            <li>Open <b>Cursor Settings → Models</b>.</li>
            <li>Under <b>OpenAI API Key</b>, paste your ShareBox key and turn it on.</li>
            <li>Turn on <b>Override OpenAI Base URL</b> and enter <code>{v1}</code>.</li>
            <li>Pick a model this grant allows.</li>
          </ol>
          <p className="hint">Cursor calls the base URL from its own servers, so it needs a public ShareBox address (not localhost). Cursor&apos;s own features, such as Tab completion, still use your Cursor plan.</p>
        </div>
      )}

      {tool === "other" && (
        <div role="tabpanel">
          <p>Cline, Continue, Aider and most other tools have an &quot;OpenAI-compatible&quot; option. Use:</p>
          <CodeBlock label="Settings" code={`API key:  ${key}\nBase URL: ${v1}`} />
          <p className="hint">Anthropic-format tools use <code>{host}</code> as the base URL instead.</p>
        </div>
      )}
    </div>
  );
}
