import type { ReactNode } from "react";
import { TriangleAlertIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

// what a state that a newcomer may not know means, on hover
export const MEANS: Record<string, string> = {
  staged: "finished in its own branch, not merged yet",
  deferred: "a question or idea kept for later, not work yet",
  superseded: "a newer entry has taken its place",
  shelved: "put aside; it may come back",
  planned: "a stage that is not opened yet",
  dropped: "given up, not done",
};

// the status badge: running is filled, open is red (white on red-600 is 4.8:1,
// on red-700 6.5:1), staged is amber, the rest are plain outlines. `children` overrides the text.
export function StatusBadge({
  status,
  className,
  children,
}: {
  status: string;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <Badge
      title={MEANS[status]}
      variant={status === "running" ? "default" : "outline"}
      className={cn(
        status === "open" && "border-transparent bg-red-600 text-white dark:bg-red-700",
        // staged (done, not landed): amber, apart from running (filled), open (red) and done (outline)
        status === "staged" && "border-transparent bg-amber-200 text-amber-900 dark:bg-amber-900 dark:text-amber-100",
        className,
      )}
    >
      {children ?? status}
    </Badge>
  );
}

// the sign of an entry to check again, with the words of rk. Without a colour: in the trace
// every colour is a relation's
export function AgainSign({ children }: { children: ReactNode }) {
  return (
    <span data-again className="flex w-fit items-start gap-1 rounded-sm bg-foreground px-1.5 py-0.5 text-xs font-medium text-background">
      <TriangleAlertIcon aria-hidden="true" className="mt-0.5 size-3 shrink-0" />
      <span className="min-w-0 break-words">{children}</span>
    </span>
  );
}
