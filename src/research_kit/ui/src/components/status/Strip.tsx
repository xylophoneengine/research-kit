// the strip `Since your last visit`
import {
  type Choice,
  flip,
  KIND_WORD,
  kindOn,
  KINDS,
  shownItems,
  type Steps,
  type Strip,
} from "@/lib/overview";
import { count } from "@/lib/utils";
import { BOX, idCol, Line, Muted, TITLE } from "@/components/shared/Chapter";
import { MEANS } from "@/components/shared/StatusBadge";
import { MORE, Rows, TEXT_BUTTON } from "@/components/shared/Rows";
import { fmtTs } from "@/lib/entry";
import { HEAD } from "@/components/status/Named";
import { IdLink, Linked } from "@/components/shared/IdLink";
import { useStored } from "@/lib/stored";

const KEY = "rk-ui-overview-kinds"; // the strip's switches set by hand: {"<kind>": true|false}

const ITEMS = 12; // items of the strip shown before "show more"

const MINE = "#/list?owner=user"; // all open entries of the user, of every type (D-704)

const RUNNING = "#/list?status=running&type=task,debt";

const STEPS = 3; // entries that come next shown before "show more"

const NO_STEPS: Steps = { items: [], total: 0 };

// the switches set by hand; anything but an object of booleans counts as none
function readChoice(v: unknown): Choice {
  const ok =
    typeof v === "object" && v !== null && !Array.isArray(v) && Object.values(v).every((x) => typeof x === "boolean");
  return ok ? (v as Choice) : {};
}

const SINCE = [["visit", "since my last visit"], ["2", "two days"], ["7", "a week"]] as const;

export type Since = (typeof SINCE)[number][0];

const LAST: Record<Since, string> = { visit: "", "2": "The last two days", "7": "The last seven days" };

export const readSince = (v: unknown): Since => (v === "2" || v === "7" ? v : "visit");

export const pill = (on: boolean): string =>
  "rounded-full border px-2.5 py-0.5 text-xs " +
  (on ? "bg-secondary font-medium text-secondary-foreground" : "text-muted-foreground hover:bg-muted");

// what is in work or comes next, the first of it; the server left out some of what is in work: the
// list has them. What comes next is here in full, since no filter of the list names the same entries
function StepRows({ of }: { of: Steps }) {
  const left = of.total - of.items.length;
  return (
    <>
      {of.items.length > 0 && (
        <Rows
          rows={of.items}
          n={STEPS}
          first={idCol}
          main={TITLE}
          side={[
            ["status", (x) => x.status === "staged" && <span title={MEANS.staged}>staged</span>],
            ["when", (x) => fmtTs(x.ts)],
          ]}
        />
      )}
      {left > 0 && (
        <a href={RUNNING} className={MORE}>
          +{left} more
        </a>
      )}
    </>
  );
}

// what waits for the user, and how many questions they put off
function NeedsYou({ s }: { s: Strip }) {
  return (
    <Line name="Needs you">
      {s.needs.length + s.put_off === 0 && <Muted>nothing waits for you</Muted>}
      {s.needs.length > 0 && (
        <Rows
          rows={s.needs}
          n={ITEMS}
          first={idCol}
          main={TITLE}
          side={[["why", (x) => x.why && <Linked text={x.why} />]]}
        />
      )}
      {s.put_off > 0 && (
        <a
          href={MINE}
          title="everything open that is yours, in the list"
          className={
            "text-muted-foreground underline-offset-2 hover:text-foreground hover:underline" +
            (s.needs.length > 0 ? " block w-fit" : "")
          }
        >
          {s.needs.length > 0 && "and "}
          <span title={MEANS.deferred}>{count(s.put_off, "deferred question")}</span>
        </a>
      )}
    </Line>
  );
}

// what the last session was on, and the tasks and debts in work
function YouWereOn({ on, work }: { on: Strip["on"]; work: Steps }) {
  return (
    <Line name="You were on">
      {on.id && (
        <p className="mb-1.5">
          <Linked text={on.title ?? ""} />{" "}
          <Muted>
            <IdLink id={on.id} />, {fmtTs(on.ts ?? "")}
          </Muted>
        </p>
      )}
      {work.items.some((x) => x.status === "done") && (
        <p className="mb-1.5">
          <Muted>no task or debt is in work; last finished:</Muted>
        </p>
      )}
      <StepRows of={work} />
      {!on.id && work.items.length === 0 && <Muted>no task or debt is in work, none was finished yet</Muted>}
    </Line>
  );
}

// the switches set by hand and the way to set them
type Kinds = { choice: Choice; put: (c?: Choice) => void };

// the row of switches: which kinds of change the list below shows
function KindSwitches({ counts, kinds }: { counts: Strip["counts"]; kinds: Kinds }) {
  const { choice, put } = kinds;
  const all = KINDS.every((k) => choice[k] === true);
  const switches = KINDS.map((k) => (
    <button
      key={k}
      type="button"
      aria-pressed={kindOn(choice, k)}
      className={pill(kindOn(choice, k))}
      onClick={() => put(flip(choice, k))}
    >
      {KIND_WORD[k]} {counts[k] ?? 0}
    </button>
  ));
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-labelledby="strip-filter">
      <span id="strip-filter" className="text-xs text-muted-foreground">
        Show in this list:
      </span>
      {switches.slice(0, -1)}
      {/* these stay together when the buttons wrap */}
      <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
        {switches.at(-1)}
        <button
          type="button"
          aria-pressed={all}
          className={TEXT_BUTTON}
          onClick={() => put(Object.fromEntries(KINDS.map((k) => [k, true])))}
        >
          all
        </button>
        {Object.keys(choice).length > 0 && (
          <button
            type="button"
            title="releases, stages, decisions, pinned events, dropped and finished work"
            className={TEXT_BUTTON}
            onClick={() => put({})}
          >
            reset
          </button>
        )}
      </span>
    </div>
  );
}

// the changes since a time, by kind
function WhatHappened({ s, since, onSince }: { s: Strip; since: Since; onSince: (s: Since) => void }) {
  const [choice, put] = useStored(KEY, readChoice);
  const kinds: Kinds = { choice, put };
  const items = shownItems(s.items, choice);
  return (
    <Line name="What happened">
      <div className="mb-1.5 flex flex-wrap items-center gap-1.5" role="group" aria-label="time">
        {SINCE.map(([k, word]) => (
          <button key={k} type="button" aria-pressed={since === k} className={pill(since === k)} onClick={() => onSince(k)}>
            {word}
          </button>
        ))}
      </div>
      <KindSwitches counts={s.counts} kinds={kinds} />
      <div data-items className="mt-2">
        {items.length > 0 ? (
          <Rows
            rows={items}
            n={ITEMS}
            first={idCol}
            main={TITLE}
            group={(x) => KIND_WORD[x.kind as keyof typeof KIND_WORD]}
            side={[
              ["what happened", (x) => <Linked text={x.what || x.kind} />],
              ["stage", (x) => x.stage && <IdLink id={x.stage} />],
              ["when", (x) => fmtTs(x.ts)],
            ]}
          />
        ) : (
          <Muted>{s.items.length ? "nothing of the kinds switched on above" : "nothing happened"}</Muted>
        )}
        {s.items_total > s.items.length && (
          <p className="text-xs text-muted-foreground">
            {s.items.length} of {s.items_total} changes; the timeline tab has them all
          </p>
        )}
      </div>
    </Line>
  );
}

// what comes next: the note of the last session, and the next entries
function Next({ next, coming }: { next: string; coming: Steps }) {
  return (
    <Line name="Next">
      {next && (
        <p className="mb-1.5">
          <Linked text={next} />
        </p>
      )}
      <StepRows of={coming} />
      {!next && coming.items.length === 0 && <Muted>nothing is staged, no task is open but yours</Muted>}
    </Line>
  );
}

export function StripView({ s, now, since, onSince }: { s: Strip; now: Date; since: Since; onSince: (s: Since) => void }) {
  const { work = NO_STEPS, coming = NO_STEPS } = s;
  // a visit while the clock was wrong: the lines it knew decide, its date says nothing
  const visit = new Date(s.since) > now ? "dated ahead of this computer's clock" : fmtTs(s.since);
  return (
    <section data-strip className={BOX}>
      <h2 className={HEAD + " text-base font-medium"}>
        {LAST[since] || (s.known ? "Since your last visit" : "The last seven days")}{" "}
        <span className="text-sm font-normal text-muted-foreground">
          {since !== "visit"
            ? `(since ${fmtTs(s.since).slice(0, 10)})`
            : s.known ? `(${visit})` : `(since ${fmtTs(s.since).slice(0, 10)}; no earlier visit is known on this computer)`}
        </span>
      </h2>
      <dl>
        <NeedsYou s={s} />
        <YouWereOn on={s.on} work={work} />
        <WhatHappened s={s} since={since} onSince={onSince} />
        <Next next={s.next} coming={coming} />
      </dl>
    </section>
  );
}
