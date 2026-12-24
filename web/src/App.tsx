import { useEffect, useState } from "react";
import { Desk } from "./Desk";
import { useLive } from "./live";
import { Log } from "./Log";
import { MemoryPage } from "./MemoryPage";
import { useRecording } from "./recording";
import { Results } from "./Results";
import { Score } from "./Score";
import { Services } from "./Services";
import type { Index, Run, View } from "./types";
import { clock, headline } from "./words";

const CODE = "https://github.com/anshumann7773/nightshift-agents";

function useRoute(): string[] {
  const read = () => location.hash.replace(/^#\/?/, "").split("/");
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const change = () => { setRoute(read()); window.scrollTo(0, 0); };
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  return route;
}

export function App() {
  const [page, id] = useRoute();
  const [live, setLive] = useState<boolean | null>(null);
  const [faults, setFaults] = useState<Record<string, string>>({});
  const [index, setIndex] = useState<Index | null>(null);

  useEffect(() => {
    if (import.meta.env.VITE_ONLY_RECORDINGS) setLive(false);  // the public demo has no server
    else fetch("api/faults").then(answer => answer.ok ? answer.json() : Promise.reject())
      .then(names => { setFaults(names); setLive(true); }).catch(() => setLive(false));
    fetch("recordings/index.json").then(answer => answer.json()).then(setIndex).catch(() => setIndex(null));
  }, []);

  if (live === null) return null;
  const tab = (name: string, title: string) => <a href={`#/${name}`} aria-current={page === name || (page === "run" && name === (live ? "results" : "")) ? "page" : undefined}>{title}</a>;
  return <>
    <header className="top">
      <a className="logo" href="#/">Nightshift</a>
      <nav>{tab("", live ? "Live" : "Incident")}{tab("results", "Results")}{tab("memory", "Memory")}<a href={CODE}>Code</a></nav>
      <p>AI agents on call for a small payments shop</p>
    </header>
    {page === "results" ? <Results index={index} />
      : page === "memory" ? <MemoryPage live={live} />
      : live && page !== "run" ? <LivePage faults={faults} />
      : <Replay index={index} id={id} />}
  </>;
}

function Stage({ view, children, onSeek, onPick }: {
  view: View; children?: React.ReactNode; onSeek?: (time: number) => void; onPick: (event: number) => void;
}) {
  const sample = view.samples.at(-1);
  const [title, line] = headline(view.events, sample, !!view.question, view.single);
  const closed = view.events.some(event => event.kind === "closed");
  return <section className={`stage ${closed || !sample?.alarms.length ? "calm" : "alarm"}`}>
    <div className="wide">
      <h1>{title}</h1>
      <p className="line" aria-live="polite">{line}</p>
      <Score view={view} onSeek={onSeek} onPick={onPick} />
      {children}
    </div>
  </section>;
}

/** The question of the team can be below the edge of the screen. This button leads to it. */
const Answer = () => <button className="yes" onClick={() => {
  const desk = document.querySelector<HTMLElement>(".desk");
  desk?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center" });
  desk?.querySelector<HTMLElement>("button, textarea")?.focus({ preventScroll: true });
}}>Answer the team</button>;

function LivePage({ faults }: { faults: Record<string, string> }) {
  const live = useLive(true);
  const [picked, setPicked] = useState<number | null>(null);
  const [problem, setProblem] = useState("");
  const alarm = !!live.view.samples.at(-1)?.alarms.length;
  const quiet = live.closed || (!live.view.events.length && !alarm);
  const attempt = (action: Promise<unknown>) => { setProblem(""); action.catch(error => setProblem(error.message)); };
  return <main>
    <Stage view={live.view} onPick={setPicked}>
      {live.view.question && <div className="player"><Answer /></div>}
      {!live.online && <p className="problem">The shop does not answer. It may be restarting.</p>}
    </Stage>
    <div className="wide columns">
      <section className="story">
        {live.view.events.length ? <Log single={live.view.single} events={live.view.events} picked={picked} />
          : <p className="empty">The team writes its log here as soon as an alarm rings.</p>}
      </section>
      <aside>
        {live.view.question && <Desk key={live.view.question.id} question={live.view.question} recorded={false} onAnswer={live.answer} />}
        <Services sample={live.view.samples.at(-1)} />
        <section className="faults">
          <h2>Break the shop</h2>
          <p>{quiet ? "Each of these really happens to the running shop." : "Wait until this incident is closed."}</p>
          <ul>{Object.entries(faults).map(([name, title]) => <li key={name}>
            <button disabled={!quiet} onClick={() => attempt(live.breakShop(name))}>{title}</button></li>)}</ul>
          <button className="plain" onClick={() => attempt(live.reset())}>Put everything back in order</button>
          {problem && <p className="problem">{problem}</p>}
        </section>
      </aside>
    </div>
  </main>;
}

function Replay({ index, id }: { index: Index | null; id?: string }) {
  const asked = index?.runs.find(other => other.id === id);
  const set = index?.sets.find(other => other.name === asked?.set) ?? index?.sets[0];
  const all = index?.runs.filter(run => run.set === set?.name) ?? [];
  // The front page shows the double charge: it needs a person, and more than one repair.
  const run: Run | undefined = asked ?? all.filter(run => run.fault === "double_charge" && run.solved)
    .sort((a, b) => a.seconds - b.seconds)[0] ?? all[0];
  const mine = all.filter(other => other.round === run?.round);
  const player = useRecording(run?.id ?? null);
  const [picked, setPicked] = useState<number | null>(null);
  const { view } = player;
  if (!index || !run || !set) return <main className="wide"><p className="empty">There are no recordings yet. Run evaluate.py and then tools/recordings.py.</p></main>;
  return <main>
    {view ? <Stage view={view} onSeek={player.seek} onPick={setPicked}>
      <div className="player">
        {view.question ? <Answer /> : <button className="yes" onClick={() => player.ended ? (player.seek(view.start), player.setPlaying(true)) : player.setPlaying(!player.playing)}>
          {player.ended ? "Play again" : player.playing ? "Pause" : "Play"}</button>}
        <div role="group" aria-label="Speed">{[1, 8, 30].map(speed =>
          <button key={speed} aria-pressed={player.speed === speed} onClick={() => player.setSpeed(speed)}>{speed}×</button>)}</div>
        <span>{view.now < view.alarm ? "The alarm starts to ring" : `${clock(view.now - view.alarm)} after the alarm`}</span>
        <span className="note">A recording of a real run: {set.about}, with {run.model}, an open model on one GPU.</span>
      </div>
    </Stage> : <section className="stage loading" />}
    <div className="wide columns">
      <section className="story">{view && <Log key={run.id} single={view.single} events={view.events} picked={picked} />}</section>
      <aside>
        {view?.question && <Desk key={view.question.id} question={view.question} recorded onAnswer={player.approve} />}
        {view && <Services sample={view.samples.at(-1)} />}
        <section className="faults">
          <h2>Watch another incident</h2>
          <ul>{mine.map(other => <li key={other.id}>
            <a href={`#/run/${other.id}`} aria-current={other.id === run.id ? "true" : undefined}>{index.faults[other.fault]}
              {!other.solved && <small>not solved</small>}</a></li>)}</ul>
        </section>
      </aside>
    </div>
  </main>;
}
