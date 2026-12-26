// an entry's id and title, and the shaded head of a box
import { IdLink, Linked } from "@/components/shared/IdLink";
import type { Ref } from "@/lib/overview";

// an entry as its id and its title
export function Named({ e }: { e: Partial<Ref> }) {
  return (
    <>
      <IdLink id={e.id ?? ""} /> <Linked text={e.title ?? ""} />
    </>
  );
}

export const HEAD = "bg-muted px-3 py-2"; // the shaded head of a box
