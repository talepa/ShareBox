"use client";

import { useId, useState } from "react";

export default function CopyField({ label, value, mono = true }: { label: string; value: string; mono?: boolean }) {
  const id = useId();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      setState("failed");
    }
    setTimeout(() => setState("idle"), 2000);
  }

  return (
    <div className="copy">
      <label htmlFor={id}>{label}</label>
      <div className="copyrow">
        <input id={id} readOnly value={value} className={mono ? "mono" : undefined} onFocus={(e) => e.currentTarget.select()} />
        <button type="button" className="ghost" onClick={copy}>
          {state === "copied" ? "Copied" : state === "failed" ? "Select and copy" : "Copy"}
        </button>
      </div>
    </div>
  );
}
