// one filter menu: any number of its choices
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

export function Multi({
  label,
  options,
  selected,
  onChange,
}: {
  label: string;
  options: { value: string; text: string }[];
  selected: string[];
  onChange: (v: string[]) => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm">
          {label}
          {selected.length > 0 && (
            <span className="text-muted-foreground">({selected.length})</span>
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        <DropdownMenuItem
          className="sticky top-0 z-10 bg-popover text-muted-foreground"
          onSelect={(ev) => {
            ev.preventDefault(); // keep the menu open
            onChange([]);
          }}
        >
          clear
        </DropdownMenuItem>
        {options.map((o) => (
          <DropdownMenuCheckboxItem
            key={o.value}
            checked={selected.includes(o.value)}
            onSelect={(ev) => ev.preventDefault()} // keep the menu open
            onCheckedChange={(on) =>
              onChange(on ? [...selected, o.value] : selected.filter((s) => s !== o.value))
            }
          >
            <span className="max-w-[32ch] truncate" title={o.text}>
              {o.text}
            </span>
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
