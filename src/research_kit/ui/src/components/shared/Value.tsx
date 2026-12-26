// one stored value as the page shows it: text, list, file line
import type { FileChange } from "@/lib/types";
import { MORE, useCut } from "@/components/shared/Rows";
import { nat } from "@/lib/entry";
import { ID_ONLY } from "@/lib/links";
import { IdLink, Linked } from "@/components/shared/IdLink";
import { traceHref } from "@/lib/trace";
import { useState } from "react";

// "+12 -3" for a file's line counts; "binary" when the kit sent -1
export function fileStat(f: FileChange): string {
  return f.add < 0 || f.del < 0 ? "binary" : `+${f.add} -${f.del}`;
}

// cut at 80 characters, but never inside an id (T-20 would be a different entry)
function cut80(s: string): number {
  let n = 80;
  while (n < 92 && n < s.length && /[A-Za-z0-9-]/.test(s[n - 1]) && /[A-Za-z0-9-]/.test(s[n])) n++;
  return n;
}

type Shown<T> = { v: T; own?: string };

const ADDRESS = /^https?:\/\/\S+$/i; // the only schemes that become a link

const HASH = /^[0-9a-f]{7,40}$/; // a commit

const LINES = 5; // paths and files of a list shown before "show more"

const WORDS = 12; // ids and commits, which stand side by side

// one field value of an event as a person reads it, never as JSON (history, timeline log);
// `plain`: the ids in a text are no links
export function Val({ v, own, plain }: Shown<unknown> & { plain?: boolean }) {
  if (v === "" || v == null || (typeof v === "object" && Object.keys(v).length === 0)) {
    return <span className="text-muted-foreground">none</span>;
  }
  if (typeof v === "string") {
    return ADDRESS.test(v) ? <Item v={v} /> : <Text v={v} own={own} plain={plain} />;
  }
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v !== "object") return String(v);
  if (Array.isArray(v)) return <List v={v} own={own} />;
  if (isFile(v)) return <FileLine f={v} />;
  return Object.entries(v).map(([k, x], i) => (
    <span key={k}>
      {i > 0 && ", "}
      {k} <Val v={x} own={own} />
    </span>
  ));
}

// ids (sorted) and commits side by side, anything else a line each
function List({ v, own }: Shown<unknown[]>) {
  const all = (re: RegExp): boolean => v.every((x) => typeof x === "string" && re.test(x));
  const sorted = all(ID_ONLY);
  const inline = sorted || all(HASH);
  const [shown, more] = useCut(sorted ? ([...v] as string[]).sort(nat) : v, inline ? WORDS : LINES);
  return (
    <>
      {shown.map((x, i) => (
        // a dot before each path: where it breaks, its second line stays apart from the next path
        <span
          key={i}
          className={
            inline || v.length === 1 ? undefined : typeof x === "string" ? "flex gap-1.5 before:content-['•']" : "block"
          }
        >
          {inline && i > 0 && ", "}
          <span className="min-w-0">
            {typeof x === "string" ? <Item v={x} own={own} /> : <Val v={x} own={own} />}
          </span>
        </span>
      ))}
      {more && <span className="block">{more}</span>}
    </>
  );
}

// one text of a list, one reference: an address and an id are links, a click copies a path
export function Item({ v, own }: Shown<string>) {
  if (ADDRESS.test(v)) {
    return (
      <a href={v} target="_blank" rel="noopener noreferrer" className="break-all text-primary hover:underline">
        {v}
      </a>
    );
  }
  if (ID_ONLY.test(v)) return <IdLink id={v} />;
  if (HASH.test(v)) return <span className="font-mono">{v}</span>;
  if (v && (/[\\/]/.test(v) || !/\s/.test(v))) return <CopyPath path={v} />;
  return <Val v={v} own={own} />;
}

const HASHES = 6; // commits of an entry shown before "show more"

// T-563: an entry's commits, 7 characters each; a click opens its trace
export function Commits({ hashes }: { hashes: string[] }) {
  const [shown, more] = useCut(hashes, HASHES);
  return (
    <>
      {shown.map((h) => (
        <span key={h}>
          <a href={traceHref(h)} title={`trace of commit ${h}`} className="font-mono text-primary hover:underline">
            {h.slice(0, 7)}
          </a>{" "}
        </span>
      ))}
      {more}
    </>
  );
}

// a text, cut at 80 characters: "show more" at the cut, "show less" on a line of its own below
function Text({ v: s, own, plain }: Shown<string> & { plain?: boolean }) {
  const [more, setMore] = useState(false);
  const n = cut80(s);
  const text = (t: string): React.ReactNode => (plain ? t : <Linked text={t} own={own} />);
  if (s.length <= n) return <span className="whitespace-pre-wrap">{text(s)}</span>;
  return (
    <span className="whitespace-pre-wrap">
      {text(more ? s : s.slice(0, n) + "\u2026")}{" "}
      <button
        type="button"
        aria-expanded={more}
        className={MORE + (more ? " block" : "")}
        onClick={() => setMore(!more)}
      >
        {more ? "show less" : "show more"}
      </button>
    </span>
  );
}

// the status letter of a file, in colour: A green, M amber, D red, R blue
const LETTER: Record<FileChange["status"], string> = {
  A: "text-green-600 dark:text-green-400",
  M: "text-amber-600 dark:text-amber-400",
  D: "text-red-600 dark:text-red-400",
  R: "text-blue-600 dark:text-blue-400",
};

// a file as the kit writes it today; an older kit's has no status: its fields are read out
const isFile = (v: object): v is FileChange => {
  const f = v as Partial<FileChange>;
  return typeof f.path === "string" && Object.hasOwn(LETTER, f.status ?? "") && typeof f.add === "number" && typeof f.del === "number";
};

// a path; a click copies it and says so
function CopyPath({ path, children = path }: { path: string; children?: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const copy = (): void => {
    try {
      void navigator.clipboard?.writeText(path).then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }, () => {});
    } catch {
      // no clipboard (insecure context, blocked): nothing to copy to
    }
  };
  return (
    <>
      <button
        type="button"
        title="copy path"
        className="min-w-0 break-all text-left font-mono hover:underline"
        onClick={copy}
      >
        {children}
      </button>
      {copied && <> <span className="text-muted-foreground">copied</span></>}
    </>
  );
}

// one file, like a line of `git diff --stat`: letter, path (a rename: old -> new), +add -del,
// short commit. "entries" asks for the list of every entry that touched the path. The letter
// stands alone at the left: a long path breaks beside it, not below it.
export function FileLine({ f, onFile }: { f: FileChange; onFile?: (path: string) => void }) {
  return (
    <span data-file={f.path} className="flex items-baseline gap-x-2 text-xs">
      <span data-status={f.status} className={"w-3 shrink-0 font-mono font-semibold " + LETTER[f.status]}>
        {f.status}
      </span>
      <span className="flex min-w-0 flex-wrap items-baseline gap-x-2">
        <CopyPath path={f.path}>{f.status === "R" && f.old ? `${f.old} -> ${f.path}` : f.path}</CopyPath>
        <span className="font-mono text-muted-foreground">{fileStat(f)}</span>
        {f.commit && <span className="font-mono text-muted-foreground">{f.commit}</span>}
        {onFile && (
          <button
            type="button"
            title="list every entry that touched this file"
            className="text-primary hover:underline"
            onClick={() => onFile(f.path)}
          >
            entries
          </button>
        )}
      </span>
    </span>
  );
}
