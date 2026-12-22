import { diffLineClass, diffParts, type DiffResponse } from "@/lib/ledger";

const lineColors: Record<ReturnType<typeof diffLineClass>, string> = {
  add: "text-green-700 dark:text-green-300",
  del: "text-red-700 dark:text-red-300",
  hunk: "text-muted-foreground",
  meta: "text-muted-foreground",
  context: "",
};

type File = DiffResponse["files"][number];

// one file: a shaded bar that stays at the top while its lines scroll by, so that one
// always sees which file and commit they belong to
function FileDiff({ file }: { file: File }) {
  const { path, add, del, lines } = diffParts(file.header, file.patch);
  return (
    <details open className="rounded-md border">
      <summary className="sticky top-0 z-10 cursor-pointer rounded-t-md bg-muted px-2 py-1.5 font-mono text-xs">
        <span className="inline-flex w-[calc(100%-1.25rem)] flex-wrap justify-between gap-x-3 align-top">
          <span className="min-w-0 font-semibold break-all">
            {path}
            {file.truncated && <span className="font-normal text-muted-foreground"> (truncated)</span>}
          </span>{" "}
          <span className="ml-auto whitespace-nowrap">
            {!file.truncated && add + del > 0 && (
              <>
                <span className={lineColors.add}>+{add}</span> <span className={lineColors.del}>-{del}</span>{" "}
              </>
            )}
            <span className="text-muted-foreground">{file.commit}</span>
          </span>
        </span>
      </summary>
      <pre className="overflow-x-auto border-t p-2 font-mono text-xs">
        {lines.map((line, j) => (
          <span key={j} className={lineColors[diffLineClass(line)]}>{line}{"\n"}</span>
        ))}
      </pre>
    </details>
  );
}

export function DiffView({ diff }: { diff: DiffResponse }) {
  return (
    <div className="space-y-4">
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
        <FileDiff key={`${file.commit}:${file.header}:${i}`} file={file} />
      ))}
    </div>
  );
}
