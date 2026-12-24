import type { Call, Event, Sample } from "./types";

export const NAMES: Record<string, string> = {
  lead: "Lead", observer: "Observer", changes: "Changes", database: "Database", partners: "Partners",
  rules: "Rules", person: "Person", shop: "Shop", memory: "Memory", system: "Pager",
};

const text = (value: unknown) => typeof value === "string" ? value : JSON.stringify(value);

/** What an agent did, in words instead of a function call. */
export function phrase(name: string, given: Record<string, unknown>): string {
  const a = given as Record<string, string>;
  switch (name) {
    case "service_overview": return "looked at the numbers of all services";
    case "read_logs": return `read the logs of ${a.service}${a.contains ? ` for "${a.contains}"` : ""}`;
    case "recent_changes": return "listed the recent changes";
    case "show_change": return `opened change ${a.change_id ?? a.id ?? a.number ?? ""}`;
    case "read_settings": return "read the settings";
    case "database_sessions": return "listed the database sessions";
    case "run_sql": return `asked the database: ${a.query?.replace(/\s+/g, " ")}`;
    case "redis_overview": return "looked into Redis";
    case "test_banks": return "tested both banks";
    default: return `${name}(${Object.entries(given).map(([key, value]) => `${key}: ${text(value)}`).join(", ")})`;
  }
}

export function wish(call: Call): string {
  const a = call.arguments as Record<string, any>;
  switch (call.name) {
    case "restart_service": return `restart ${a.service}`;
    case "rollback_service": return `roll ${a.service} back to v${a.version}`;
    case "set_config": return `set ${a.name ?? a.key ?? a.setting} to ${text(a.value)}`;
    case "create_index": return `create an index on ${a.table}(${a.columns ?? a.column})`;
    case "end_database_session": return `end database session ${a.pid ?? ""}`;
    case "delete_cache_keys": return `delete the keys ${a.pattern ?? ""} from Redis`;
    case "move_to_dead_letters": return "move the broken receipt out of the queue";
    case "refund_charges": return "refund the double charges";
    case "ask_human": return "ask the person on call";
    case "close_incident": return "close the incident";
    default: return phrase(call.name, call.arguments);
  }
}

export const clock = (seconds: number) =>
  `${Math.floor(Math.max(0, seconds) / 60)}:${String(Math.floor(Math.max(0, seconds) % 60)).padStart(2, "0")}`;

export const number = (value: number) => value.toLocaleString("en-US");

/** The state of the incident in one short sentence, and what is going on in another. */
export function headline(events: Event[], sample: Sample | undefined, waiting: boolean, single: boolean): [string, string] {
  const last = events.at(-1);
  const closed = events.find(event => event.kind === "closed");
  if (closed) {
    const took = clock(closed.time - events[0].time);
    if (closed.data.outcome === "nothing_broken") return ["Nothing was broken.", `The team left the shop alone after ${took} minutes.`];
    if (closed.data.outcome === "handed_over") return ["Handed over to a person.", `The team stopped after ${took} minutes.`];
    return [`Repaired in ${took} minutes.`, closed.data.summary || closed.data.cause];
  }
  const alarm = sample?.alarms[0]?.replace(/(\d+)\.\d+/, "$1");
  const title = alarm ? `${alarm[0].toUpperCase()}${alarm.slice(1)}.` : events.length ? "The alarm has stopped." : "The shop is fine.";
  if (waiting) return [title, "The team needs you."];
  if (!last) return [title, alarm ? "The team is being called." : "Nobody has to wake up. Break something."];
  if (last.kind === "trouble") return [title, "The team can't work. The log below says why."];
  if (last.kind === "answered" && last.data.decision !== "reject") return [title, "The repair is running."];
  if (last.kind === "repaired") return [title, "The team measures if the repair helped."];
  const open = new Set<string>();
  for (const event of events) {
    if (event.kind === "started") open.add(event.actor);
    if (event.kind === "reported") open.delete(event.actor);
  }
  if (open.size) return [title, `${listing([...open].map(name => NAMES[name]))} ${open.size > 1 ? "are" : "is"} looking.`];
  return [title, single ? "The agent is thinking." : "The lead is thinking."];
}

export const listing = (names: string[]) =>
  names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
