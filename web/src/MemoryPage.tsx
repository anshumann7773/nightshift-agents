import { useEffect, useState } from "react";
import { Rich } from "./Rich";
import type { Memory } from "./types";

/** A memory is one line of text for the model. For people, the cause and the repairs stand apart. */
function Told({ text }: { text: string }) {
  const [cause, steps] = text.replace(/^Cause: /, "").split(/ ?Repairs in this order: /);
  return <>
    <p><Rich text={cause} /></p>
    {steps && <ol>{steps.split(/(?:^| )\d+\. [a-z_]+: /).filter(Boolean).map((step, index) => <li key={index}>{step}</li>)}</ol>}
  </>;
}

export function MemoryPage({ live }: { live: boolean }) {
  const [memories, setMemories] = useState<Memory[] | null>(null);
  useEffect(() => {
    fetch(live ? "api/memories" : "recordings/memories.json").then(answer => answer.json()).then(setMemories).catch(() => setMemories([]));
  }, [live]);
  return <main className="wide text">
    <h1>What the team remembers</h1>
    <p className="line">A memory is written only after the shop itself was measured to work again, or when a person says no.
      When a similar alarm rings, the lead reads it before it starts.</p>
    {memories?.length === 0 && <p className="empty">Nothing yet. The first memory appears when an incident is closed.</p>}
    <ul className="memories">{memories?.map(memory => <li key={memory.id} className={memory.kind}>
      <Told text={memory.text} />
      <small>{memory.kind === "advice" ? "Said by a person" : memory.worked + memory.failed === 0 ? "Not used again yet"
        : `Helped ${memory.worked} of ${memory.worked + memory.failed} times`}</small>
    </li>)}</ul>
  </main>;
}
