// The settings that the browser keeps. Blocked storage: nothing is read, nothing persists.
import { useState } from "react";

// the stored value: parsed JSON, else the text as it is (a plain word); undefined: none
export function readStored(key: string): unknown {
  let text: string | null = null;
  try {
    text = localStorage.getItem(key);
    return text === null ? undefined : JSON.parse(text);
  } catch {
    return text ?? undefined;
  }
}

// stores `text`; undefined removes the setting
export function writeStored(key: string, text: string | undefined): void {
  try {
    if (text === undefined) localStorage.removeItem(key);
    else localStorage.setItem(key, text);
  } catch {
    // storage blocked
  }
}

// One setting. `read` checks what is stored and gives the default for anything else; `write`
// is the form it is stored in. Setting nothing removes it.
export function useStored<T>(
  key: string,
  read: (v: unknown) => T,
  write: (v: T) => string = JSON.stringify,
): [T, (v?: T) => void] {
  const [value, set] = useState<T>(() => read(readStored(key)));
  const put = (v?: T): void => {
    set(v === undefined ? read(undefined) : v);
    writeStored(key, v === undefined ? undefined : write(v));
  };
  return [value, put];
}
