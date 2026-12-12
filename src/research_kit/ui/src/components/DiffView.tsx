import { diffLineClass, type DiffResponse } from "@/lib/ledger";

const lineColors: Record<ReturnType<typeof diffLineClass>, string> = {
  add: "text-green-700 dark:text-green-300",
  del: "text-red-700 dark:text-red-300",
  hunk: "text-muted-foreground",
  meta: "text-muted-foreground",
  context: "",
};

export function DiffView({ diff }: { diff: DiffResponse }) {
  return (
    <div className="space-y-2">
      {diff.note && <p className="text-muted-foreground">{diff.note}</p>}
      {diff.source === "none" && <p className="text-muted-foreground">no diff recorded</p>}
      {diff.missing.map((hash, i) => (
        <p key={`${hash}:${i}`} className="text-muted-foreground">
          not in this checkout: <code>{hash}</code>
        </p>
      ))}
      {diff.source !== "none" && diff.files.length === 0 && diff.missing.length === 0 && (
        <p className="text-muted-foreground">no file changes to show</p>
      )}
      {diff.files.map((file, i) => (
        <details key={`${file.commit}:${file.header}:${i}`} open className="rounded-md border">
          <summary className="cursor-pointer break-all p-2 font-mono text-xs">
            {file.header}
            {file.truncated && <span className="text-muted-foreground"> (truncated)</span>}
          </summary>
          <pre className="overflow-x-auto border-t p-2 font-mono text-xs">
            {file.patch.split("\n").map((line, j) => (
              <span key={j} className={lineColors[diffLineClass(line)]}>{line}{"\n"}</span>
            ))}
          </pre>
        </details>
      ))}
    </div>
  );
}
