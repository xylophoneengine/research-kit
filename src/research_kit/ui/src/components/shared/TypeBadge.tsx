import type { ComponentProps } from "react";
import { MEANS } from "@/components/shared/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { typeClasses } from "@/lib/typeColor";

// "deferred 35": the type and the number of a letters-dash-number id, else the whole id
export function typeNumber(type: string, id: string): string {
  return `${type} ${/^[A-Za-z]+-(\d+)$/.exec(id)?.[1] ?? id}`;
}

// the type badge, coloured per type; status badges keep their own look. With `id` it
// names the entry too (T-551), the whole id in its tooltip
export function TypeBadge({ type, id, ...props }: ComponentProps<"span"> & { type: string; id?: string }) {
  return (
    <Badge variant="outline" title={id ?? MEANS[type]} className={typeClasses(type).badge} {...props}>
      {id ? typeNumber(type, id) : type}
    </Badge>
  );
}
