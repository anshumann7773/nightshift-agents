import { useEffect, useRef } from "react";
import { Rich } from "./Rich";
import type { Call, Event } from "./types";
import { clock, NAMES, phrase, wish } from "./words";

const SAID: Record<string, string> = { repaired: "repaired", nothing_broken: "nothing was broken", handed_over: "handed over to a person" };

const LOOKS = new Set(["service_overview", "read_logs", "recent_changes", "show_change", "read_settings",
  "database_sessions", "run_sql", "redis_overview", "test_banks"]);

function Details({ title, children }: { title: string; children: string }) {
  return <details><summary>{title}</summary><pre>{children}</pre></details>;
}

function Body({ event }: { event: Event }) {
  const { kind, data } = event;
  switch (kind) {
    case "opened":
      return <>
        <p>{data.alarms.join(". ")}.</p>
        {data.memories?.length > 0 && <div className="remembered">
          <p>The team remembers {data.memories.length === 1 ? "one similar incident" : `${data.memories.length} similar incidents`}.</p>
          {data.memories.map((memory: { text: string }, index: number) => <p key={index}>{memory.text}</p>)}
        </div>}
        <Details title="What the agents get to see">{data.text}</Details>
      </>;
    case "thought": {
      const calls: Call[] = data.calls;
      const tasks = calls.filter(call => call.name === "delegate");
      const others = calls.filter(call => call.name !== "delegate" && !LOOKS.has(call.name));  // the log shows looks anyway
      return <>
        {data.text && <p><Rich text={data.text} /></p>}
        {tasks.map((call, index) => <p key={index} className="task">
          <b>Asks {NAMES[String(call.arguments.specialist)] ?? "a specialist"}</b> <Rich text={String(call.arguments.task ?? "")} /></p>)}
        {others.length > 0 && !tasks.length && <p className="task"><b>Wants to</b> {others.map(wish).join(", then ")}</p>}
      </>;
    }
    case "started": return null;
    case "looked": return <Details title={phrase(data.tool, data.arguments)}>{data.text}</Details>;
    case "reported": return <p><Rich text={data.text} /></p>;
    case "judged": return <>
      <p>{data.plan}</p>
      <p className={`verdict ${data.decision}`}>
        {{ alone: "Allowed without asking", ask: "A person has to approve", never: "Forbidden" }[data.decision as string]}: {data.reason}.
      </p></>;
    case "trouble": return <p>The team can't go on, and tries again every few seconds: {data.text}</p>;
    case "refused": return <p>{data.text}</p>;
    case "impossible": return <p>Not possible: {data.text}</p>;
    case "asked": return <p><Rich text={data.question} /></p>;
    case "answered": return <p>{data.nobody ? "Nobody answered." : data.text !== undefined ? data.text || "I take over." :
      { approve: "Approved.", reject: `Rejected. ${data.reason ?? ""}`, change: "Approved with a change." }[data.decision as string]}</p>;
    case "changed": return <p>{data.text}</p>;
    case "repaired": case "failed": return <p>{data.text}</p>;
    case "verified": return <p>{data.worked ? "All alarms have stopped." : `Did not help. Still ringing: ${data.alarms.join(". ")}.`}</p>;
    case "closed": return <>
      <p><b>Closed: {SAID[data.outcome]}.</b> <Rich text={data.cause} /></p><p><Rich text={data.summary} /></p></>;
    case "saved": return <p><Rich text={data.text} /></p>;
    default: return null;
  }
}

/** What everybody said and did, newest at the bottom. */
export function Log({ events, picked, single }: { events: Event[]; picked: number | null; single: boolean }) {
  const box = useRef<HTMLOListElement>(null);
  const follow = useRef(true);

  useEffect(() => {
    if (follow.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [events.length]);

  useEffect(() => {
    const line = picked && box.current?.querySelector<HTMLElement>(`[data-event="${picked}"]`);
    if (!line) return;
    follow.current = false;
    box.current!.scrollTo({ top: line.offsetTop - 12, behavior: "smooth" });
    line.animate([{ backgroundColor: "#ffe2a6" }, { backgroundColor: "transparent" }], 1400);
  }, [picked]);

  const start = events[0]?.time ?? 0;
  const shown = events.filter(event => event.kind !== "started");
  return (
    <ol className="log" ref={box} tabIndex={0} aria-label="What the team said and did"
        onScroll={({ currentTarget: it }) => { follow.current = it.scrollHeight - it.scrollTop - it.clientHeight < 40; }}>
      {shown.map((event, index) => {
        const same = shown[index - 1]?.actor === event.actor && event.kind === "looked";
        return <li key={event.number} data-event={event.number} className={`${event.actor} ${event.kind} ${same ? "same" : ""}`}>
          <time>{clock(event.time - start)}</time>
          <div className="who">{same ? "" : event.actor === "person" ? "You" : event.actor === "lead" && single ? "Agent" : NAMES[event.actor]}</div>
          <div className="what"><Body event={event} /></div>
        </li>;
      })}
    </ol>
  );
}
