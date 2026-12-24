import { useCallback, useEffect, useRef, useState } from "react";
import type { Answer, Event, Question, Sample, View } from "./types";

const get = async (path: string) => (await fetch(`api/${path}`)).json();
const post = async (path: string, body: unknown = {}) => {
  const answer = await fetch(`api/${path}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!answer.ok) throw new Error((await answer.json()).detail);
  return answer.json();
};

/** Watches the running shop and the newest incident. */
export function useLive(active: boolean) {
  const [samples, setSamples] = useState<Sample[]>([]);
  const [events, setEvents] = useState<Event[]>([]);
  const [question, setQuestion] = useState<Question | null>(null);
  const [incident, setIncident] = useState<string | null>(null);
  const [online, setOnline] = useState(true);
  const shown = useRef<string | null>(null);
  const asked = useRef(0), newest = useRef(0);

  const load = useCallback(async (id: string) => {
    const order = ++asked.current;
    const data = await get(`incidents/${id}`);
    if (shown.current !== id || order < newest.current) return;  // a slow answer must not hide a newer one
    newest.current = order;
    setEvents(data.events);
    setQuestion(data.question);
  }, []);

  const open = useCallback((id: string | null) => {
    shown.current = id;
    setIncident(id);
    setEvents([]);
    setQuestion(null);
    if (id) load(id);
  }, [load]);

  useEffect(() => {
    if (!active) return;
    get("samples").then(setSamples);
    get("incidents").then((rows: { id: string; status: string }[]) => {
      if (rows[0] && rows[0].status !== "closed") open(rows[0].id);
    });
    const stream = new EventSource("api/stream");
    stream.addEventListener("sample", message => {
      setOnline(true);
      setSamples(old => [...old.slice(-899), JSON.parse(message.data)]);
    });
    stream.addEventListener("offline", () => setOnline(false));
    stream.addEventListener("incident", message => {
      const { id } = JSON.parse(message.data);
      if (shown.current === id) load(id); else open(id);
    });
    stream.onerror = () => setOnline(false);
    return () => stream.close();
  }, [active, load, open]);

  const now = samples.at(-1)?.time ?? Date.now() / 1000;
  const first = events[0]?.time ?? now;
  const closed = events.find(event => event.kind === "closed");
  const start = events.length ? first - 20 : now - 120;
  const end = closed ? closed.time + 15 : now;
  const view: View = {
    events, start, single: events[0]?.data.team === "single", alarm: events.length ? first : start,
    end: Math.max(end, start + 120), now: closed ? Math.min(now, end) : now, question,
    samples: samples.filter(sample => sample.time >= start && sample.time <= end),
  };
  return {
    view, online, incident, closed: !!closed,
    clear: () => open(null),
    breakShop: async (fault: string) => { open(null); await post(`break/${fault}`); },
    reset: async () => { open(null); await post("reset"); },
    answer: async (given: Answer) => {
      if (!question) return;
      await post(`questions/${question.id}/answer`, given);
      setQuestion(null);
    },
  };
}
