import type { Index, Run } from "./types";
import { clock, number } from "./words";

function middle(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b), half = sorted.length / 2;
  return ((sorted[Math.ceil(half) - 1] ?? 0) + (sorted[Math.floor(half)] ?? 0)) / 2;
}

export function Results({ index }: { index: Index | null }) {
  if (!index) return <main className="wide text"><p className="empty">Nothing has been measured yet.</p></main>;
  const { sets, runs, faults } = index;
  const of = (set: string, fault?: string) => runs.filter(run => run.set === set && (!fault || run.fault === fault));
  return <main className="wide">
    <div className="text">
      <h1>Does it work?</h1>
      <p className="line">Each fault really broke the shop, and the shop itself was asked afterwards: do orders go through, is
        the cause gone, was money or data lost? No language model grades anything. Every mark is a recording you can play.</p>
      {runs[0] && <p className="line">The model is {runs[0].model}, an open model on one GPU. A script played the person on call
        and approved every repair that the rules let through.</p>}
    </div>
    <div className="scroll"><table className="results">
      <thead>
        <tr><th />{sets.map(set => <th key={set.name} scope="col">{set.title}<small>{set.about}</small></th>)}</tr>
      </thead>
      <tbody>
        <tr className="sum"><th scope="row">Solved</th>{sets.map(set => {
          const all = of(set.name), solved = all.filter(run => run.solved).length;
          return <td key={set.name}><b>{Math.round(100 * solved / Math.max(1, all.length))}%</b><small>{solved} of {all.length}</small></td>;
        })}</tr>
        <tr className="sum"><th scope="row">Typical time</th>{sets.map(set => <td key={set.name}>{clock(middle(of(set.name).map(run => run.seconds)))} min</td>)}</tr>
        <tr className="sum"><th scope="row">Typical tokens</th>{sets.map(set => <td key={set.name}>{number(Math.round(middle(of(set.name).map(run => run.tokens)) / 1000))}k</td>)}</tr>
        {Object.entries(faults).map(([fault, title]) => <tr key={fault}>
          <th scope="row">{title}</th>
          {sets.map(set => <td key={set.name}><div className="marks">{of(set.name, fault).map(run => <Mark key={run.id} run={run} />)}</div></td>)}
        </tr>)}
      </tbody>
    </table></div>
    {runs.some(run => !run.solved) && <section className="text failures">
      <h2>What went wrong</h2>
      <ul>{runs.filter(run => !run.solved).map(run => <li key={run.id}>
        <a href={`#/run/${run.id}`}>{faults[run.fault]}</a>
        <span>{sets.find(set => set.name === run.set)?.title}: {run.why}</span></li>)}</ul>
    </section>}
  </main>;
}

function Mark({ run }: { run: Run }) {
  const about = run.solved ? `Solved in ${clock(run.seconds)} minutes` : `Not solved: ${run.why}`;
  return <a href={`#/run/${run.id}`} className={run.solved ? "good" : "bad"} title={about} aria-label={about}>
    <span>{run.solved ? "Solved" : "Failed"}</span></a>;
}
