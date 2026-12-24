import { useState } from "react";
import { Rich } from "./Rich";
import type { Answer, Question } from "./types";
import { number } from "./words";

/** The place where the team waits for a person. */
export function Desk({ question, recorded, onAnswer }: {
  question: Question; recorded: boolean; onAnswer: (answer: Answer) => Promise<void> | void;
}) {
  const [mode, setMode] = useState<"" | "reject" | "change">("");
  const [reason, setReason] = useState("");
  const [remember, setRemember] = useState(true);
  const [values, setValues] = useState<Record<string, string>>({});
  const [problem, setProblem] = useState("");
  const { data } = question;

  const send = async (answer: Answer) => {
    try { await onAnswer(answer); } catch (error) { setProblem((error as Error).message); }
  };
  const only = "This is a recording, and the person said yes here. Run Nightshift yourself to decide differently.";

  if (question.kind === "question") return (
    <form className="desk" onSubmit={event => { event.preventDefault(); send({ text: reason }); }}>
      <h2>The team asks you</h2>
      <p className="plan"><Rich text={data.question ?? ""} /></p>
      {recorded ? <button className="yes">Show the answer</button> : <>
        <textarea value={reason} onChange={event => setReason(event.target.value)} rows={3} aria-label="Your answer" autoFocus />
        <button className="yes">{data.stuck && !reason ? "Take over" : "Send answer"}</button></>}
      {problem && <p className="problem">{problem}</p>}
    </form>
  );

  return (
    <section className="desk">
      <h2>May the team do this?</h2>
      <p className="plan">{data.plan}</p>
      {!!data.money && <p className="money">Moves ₹{number(data.money)}.</p>}
      {data.why && <details><summary>Why the lead wants it</summary><p><Rich text={data.why} /></p></details>}
      {mode === "" && <div className="buttons">
        <button className="yes" onClick={() => send({ decision: "approve" })}>Approve</button>
        <button onClick={() => recorded ? setProblem(only) : setMode("change")}>Change</button>
        <button onClick={() => recorded ? setProblem(only) : setMode("reject")}>Reject</button>
      </div>}
      {mode === "reject" && <form onSubmit={event => { event.preventDefault(); send({ decision: "reject", reason, remember }); }}>
        <label>Why not? The team reads this and looks for another way.
          <textarea value={reason} onChange={event => setReason(event.target.value)} rows={3} autoFocus /></label>
        <label className="check"><input type="checkbox" checked={remember} onChange={event => setRemember(event.target.checked)} />
          Remember this for the next time</label>
        <div className="buttons"><button className="yes">Reject</button><button type="button" onClick={() => setMode("")}>Back</button></div>
      </form>}
      {mode === "change" && <form onSubmit={event => { event.preventDefault(); send({ decision: "change", arguments: values }); }}>
        {Object.entries(data.arguments ?? {}).map(([key, value]) => <label key={key}>{key}
          <input defaultValue={String(value)} onChange={event => setValues({ ...values, [key]: event.target.value })} /></label>)}
        <div className="buttons"><button className="yes">See the new plan</button>
          <button type="button" onClick={() => setMode("")}>Back</button></div>
      </form>}
      {problem && <p className="problem">{problem}</p>}
    </section>
  );
}
