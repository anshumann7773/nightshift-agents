import { useEffect, useMemo, useRef, useState } from "react";
import type { Event, View } from "./types";
import { clock, NAMES } from "./words";

const LANE = 22, CURVE = 100, LABELS = 86, WAIT = 25;
const WORKERS = ["observer", "changes", "database", "partners"];

interface Block { lane: string; from: number; to: number | null; look: string; title: string; event?: number }
interface Mark { lane: string; at: number; look: string; title: string; event: number }

/** Turns the list of events into who was busy when. */
function arrange(events: Event[]) {
  const blocks: Block[] = [], marks: Mark[] = [];
  const running = new Map<string, Block[]>();
  const start = (lane: string, from: number, look: string, title: string, event?: number) => {
    const block: Block = { lane, from, to: null, look, title, event };
    blocks.push(block);
    running.set(lane, [...running.get(lane) ?? [], block]);
  };
  const stop = (lane: string, at: number) => {
    const block = running.get(lane)?.shift();
    if (block) block.to = at;
    return block;
  };
  let open = 0, before = events[0]?.time ?? 0;
  for (const { actor, kind, data, time, number } of events) {
    const mark = (lane: string, look: string, title: string) => marks.push({ lane, at: time, look, title, event: number });
    switch (kind) {
      case "opened": start("lead", time, "think", "Reads the alarm"); break;
      case "thought": {
        if (!running.get("lead")?.length) start("lead", before, "think", "Thinks");
        Object.assign(stop("lead", time)!, { title: data.text || "Thinks", event: number });
        open = data.calls.filter((call: { name: string }) => call.name === "delegate").length;
        if (!data.calls.length) start("lead", time, "think", "Thinks");
        break;
      }
      case "started": start(actor, time, "work", data.task, number); break;
      case "looked": mark(actor, "look", data.tool); break;
      case "reported":
        stop(actor, time);
        if (--open <= 0) start("lead", time, "think", "Thinks");
        break;
      case "judged":
        mark("rules", data.decision, `${data.plan} ${data.reason}`);
        if (data.decision === "ask") start("person", time, "wait", "The team waits for an answer", number);
        if (data.decision === "alone") start("shop", time, "repair", data.plan, number);
        if (data.decision === "never") start("lead", time, "think", "Thinks");
        break;
      case "impossible": mark("rules", "never", data.text); start("lead", time, "think", "Thinks"); break;
      case "asked": start("person", time, "wait", data.question, number); break;
      case "answered":
        stop("person", time);
        mark("person", data.decision === "reject" ? "never" : "alone", data.reason ?? data.text ?? data.decision);
        if (data.decision === "approve") start("shop", time, "repair", "Repairs", number);
        if (data.decision === "reject" || !data.decision) start("lead", time, "think", "Thinks");
        break;
      case "failed": stop("shop", time); start("lead", time, "think", "Thinks"); break;
      case "verified": {
        const block = stop("shop", time);
        if (block) block.look = data.worked ? "good" : "bad";
        start("lead", time, "think", "Thinks");
        break;
      }
      case "refused": mark("rules", "never", data.text); start("lead", time, "think", "Thinks"); break;
      case "closed": stop("lead", time); break;
    }
    before = time;
  }
  return { blocks, marks };
}

/** Long waits for a person are drawn short, so that the work stays readable. */
function squeeze(view: View) {
  const waits: [number, number][] = [];
  let since: number | null = null;
  for (const event of view.events) {
    if (event.kind === "asked" || (event.kind === "judged" && event.data.decision === "ask")) since = event.time;
    if (event.kind === "answered" && since !== null) { waits.push([since, event.time]); since = null; }
  }
  if (since !== null) waits.push([since, view.now]);
  const cuts = waits.filter(([from, to]) => to - from > WAIT);
  const map = (time: number) => {
    let shift = 0;
    for (const [from, to] of cuts) {
      if (time >= to) shift += to - from - WAIT;
      else if (time > from) shift += (time - from) * (1 - WAIT / (to - from));
    }
    return time - shift;
  };
  return map;
}

export function Score({ view, onSeek, onPick }: {
  view: View; onSeek?: (time: number) => void; onPick: (event: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);

  const { blocks, marks } = useMemo(() => arrange(view.events), [view.events.length, view.events[0]?.time]);
  const single = view.events.some(event => event.kind === "looked" && event.actor === "lead");
  const lanes = ["lead", ...(single ? [] : WORKERS), "rules", "person", "shop"];
  const labels = width < 560 ? 70 : LABELS;
  const map = squeeze(view);
  const from = map(view.start), span = Math.max(1, map(view.end) - from), inner = width - labels - 6;
  const x = (time: number) => labels + (map(time) - from) / span * inner;
  const top = CURVE + 18, height = top + lanes.length * LANE + 22;
  const y = (lane: string) => top + lanes.indexOf(lane) * LANE;
  const most = Math.max(16, ...view.samples.map(sample => sample.services.customers?.[0] ?? 0));
  const bar = Math.max(1, inner / span * 2 - 0.6);
  const step = [15, 30, 60, 120, 300, 600].find(seconds => span / seconds <= (width < 560 ? 4 : 9)) ?? 1200;

  const ticks: { seconds: number; place: number }[] = [];
  for (let seconds = 0; seconds <= view.end - view.start; seconds += step) {
    const place = x(view.start + seconds);
    if (!ticks.length || place - ticks.at(-1)!.place > step / span * inner * 0.95) ticks.push({ seconds, place });
  }

  const seek = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!onSeek || event.buttons !== 1) return;
    const place = (event.clientX - event.currentTarget.getBoundingClientRect().left - labels) / inner;
    if (place >= 0) onSeek(view.start + place * (view.end - view.start));
  };

  return (
    <div className="score" ref={box}>
      <svg width={width} height={height} onPointerDown={seek} onPointerMove={seek}
           className={onSeek ? "seekable" : ""} role="img"
           aria-label="Orders of the shop over time, and which agent worked when">
        <text x={0} y={14} className="lane-name">Orders</text>
        <text x={0} y={30} className="lane-note">per second</text>
        {ticks.map(({ seconds, place }) => <g key={seconds}>
          <line x1={place} x2={place} y1={0} y2={height - 18} className="grid" />
          {place < width - 24 && <text x={place + 3} y={height - 4} className="tick">{clock(seconds)}</text>}
        </g>)}
        {view.samples.map(sample => {
          const [rate, failed] = sample.services.customers ?? [0, 0];
          const all = (rate ?? 0) / most * (CURVE - 6), lost = all * (failed ?? 0) / 100;
          return <g key={sample.time}>
            <rect x={x(sample.time)} y={CURVE - all} width={bar} height={all - lost} className="fine" />
            <rect x={x(sample.time)} y={CURVE - lost} width={bar} height={lost} className="lost" />
            <rect x={x(sample.time)} y={CURVE + 3} width={bar + 0.7} height={4}
                  className={sample.alarms.length ? "alarm" : "calm"} />
          </g>;
        })}
        {lanes.map(lane => (
          <g key={lane}>
            <line x1={labels} x2={width} y1={y(lane) + LANE / 2} y2={y(lane) + LANE / 2} className="lane" />
            <text x={0} y={y(lane) + 15} className="lane-name">{lane === "person" ? "You" : NAMES[lane]}</text>
          </g>
        ))}
        {blocks.filter(block => lanes.includes(block.lane)).map((block, index) => {
          const left = x(block.from), right = x(block.to ?? view.now);
          return <rect key={index} x={left} y={y(block.lane) + 5} width={Math.max(block.look === "wait" ? 10 : 3, right - left)} height={LANE - 10}
                       rx={2.5} className={`block ${block.look} ${block.to === null ? "running" : ""}`}
                       onClick={() => block.event && onPick(block.event)}><title>{block.title}</title></rect>;
        })}
        {marks.filter(mark => lanes.includes(mark.lane)).map((mark, index) =>
          mark.look === "look"
            ? <rect key={index} x={x(mark.at) - 1} y={y(mark.lane) + 5} width={2} height={LANE - 10} className="look" />
            : <circle key={index} cx={x(mark.at)} cy={y(mark.lane) + LANE / 2} r={5} className={`mark ${mark.look}`}
                      onClick={() => onPick(mark.event)}><title>{mark.title}</title></circle>)}
        <line x1={x(view.now)} x2={x(view.now)} y1={0} y2={height - 18} className="now" />
      </svg>
    </div>
  );
}
