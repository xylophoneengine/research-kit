import { readStored, writeStored } from "@/lib/stored";

export type Theme = "light" | "dark";

const KEY = "rk-ui-theme";

// the stored choice, else the system preference
export function initialTheme(): Theme {
  const v = readStored(KEY);
  if (v === "light" || v === "dark") return v;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

// sets or removes the `dark` class that index.css keys its variables on
export function applyTheme(t: Theme): void {
  document.documentElement.classList.toggle("dark", t === "dark");
}

export function storeTheme(t: Theme): void {
  writeStored(KEY, t);
}
