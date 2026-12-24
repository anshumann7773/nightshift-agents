import { useCallback, useEffect, useRef, useState } from "react";
import type { Event, Question, Sample, View } from "./types";

interface File { start: number; events: Event[]; samples: Sample[] }

export interface Player {
  view: View | null;
  playing: boolean;
  speed: number;
  ended: boolean;
  setPlaying(playing: boolean): void;
  setSpeed(speed: number): void;
  seek(time: number): void;
  approve(): void;
}

/** The last thing in front of a person that is not answered yet at this moment. */
function openQuestion(events: Event[]): Question | null {
  for (const event of [...events].reverse()) {
    if (event.kind === "answered") return null;
    if (event.kind === "judged" && event.data.decision === "ask") {
      const why = [...events].reverse().find(other => other.kind === "thought" && other.number < event.number);
      return { id: event.data.question, kind: "approval", data: { ...event.data, why: why?.data.text } };
    }
    if (event.kind === "asked") return { id: event.data.id, kind: "question", data: event.data };
  }
  return null;
}

/** Plays a recorded incident. Where a person had to decide, it stops and waits for the visitor. */
export function useRecording(id: string | null): Player {
  const [file, setFile] = useState<File | null>(null);
  const [now, setNow] = useState(0);
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState(8);
  const passed = useRef(new Set<number>());

  useEffect(() => {
    if (!id) return;
    let gone = false;
    setFile(null);
    passed.current = new Set();
    fetch(`recordings/${id}.json`).then(answer => answer.json()).then((data: File) => {
      if (gone) return;
      data.samples = data.samples.map(sample => ({ ...sample, time: sample.time + data.start }));
      setFile(data);
      setNow(data.start + 6);
      setPlaying(true);
    });
    return () => { gone = true; };
  }, [id]);

  const end = file ? Math.max(file.events.at(-1)?.time ?? 0, file.samples.at(-1)?.time ?? 0) : 0;

  useEffect(() => {
    if (!file || !playing) return;
    let frame = 0, last = performance.now();
    const step = (time: number) => {
      const passedSeconds = Math.min(0.1, (time - last) / 1000) * speed;
      last = time;
      setNow(old => {
        const next = Math.min(end, old + passedSeconds);
        // Stop just before the first answer of a person that the visitor has not given yet.
        const answer = file.events.find(event => event.kind === "answered" && event.time > old - 0.001
          && event.time <= next && !passed.current.has(event.number));
        return answer ? answer.time - 0.001 : next;
      });
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [file, playing, speed, end]);

  const events = file ? file.events.filter(event => event.time <= now) : [];
  const view: View | null = file && {
    events, samples: file.samples.filter(sample => sample.time <= now), start: file.start, end, now,
    alarm: file.events[0]?.time ?? file.start,
    single: file.events.some(event => event.kind === "looked" && event.actor === "lead"),
    question: openQuestion(events),
  };

  const approve = useCallback(() => {
    const next = file?.events.find(event => event.kind === "answered" && !passed.current.has(event.number)
      && event.time > now - 0.01);
    if (!next) return;
    passed.current.add(next.number);
    setNow(next.time + 0.001);
    setPlaying(true);
  }, [file, now]);

  const seek = useCallback((time: number) => {
    if (!file) return;
    // Whoever jumps over a question has answered it.
    passed.current = new Set(file.events.filter(event => event.kind === "answered" && event.time <= time)
      .map(event => event.number));
    setNow(Math.min(end, Math.max(file.start, time)));
  }, [file, end]);

  return { view, playing, speed, ended: !!file && now >= end, setPlaying, setSpeed, seek, approve };
}
