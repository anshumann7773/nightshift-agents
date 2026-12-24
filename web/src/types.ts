export interface Call { name: string; arguments: Record<string, unknown> }

export interface Event {
  number: number;
  time: number;  // seconds since 1970
  actor: string;
  kind: string;
  data: Record<string, any>;
}

/** One measurement of the shop. Numbers of a service: per second, failed in percent, slowest 5% in ms. */
export interface Sample {
  time: number;
  alarms: string[];
  waiting: number;
  twice: number;
  services: Record<string, [number | null, number | null, number | null]>;
}

export interface Question {
  id: string;
  kind: "approval" | "question";
  data: { question?: string; plan?: string; why?: string; repair?: string; arguments?: Record<string, unknown>;
          money?: number; stuck?: boolean };
}

/** Everything the page shows about one incident at one moment, live or from a recording. */
export interface View {
  events: Event[];
  samples: Sample[];
  start: number;
  alarm: number;  // all clocks count from here
  end: number;    // the right edge of the chart
  single: boolean;  // one agent without specialists
  now: number;
  question: Question | null;
}

export interface Answer {
  decision?: "approve" | "reject" | "change";
  reason?: string;
  remember?: boolean;
  arguments?: Record<string, unknown>;
  text?: string;
}

/** One row of the measurements. */
export interface Run {
  id: string;
  set: string;
  fault: string;
  round: number;
  model: string;
  solved: boolean;
  said: string;
  why: string;
  seconds: number;
  tokens: number;
  questions: number;
  cause: string;
}

export interface Index {
  faults: Record<string, string>;
  sets: { name: string; title: string; about: string }[];
  runs: Run[];
}

export interface Memory { id: string; kind: string; text: string; worked: number; failed: number; created_at?: string }
