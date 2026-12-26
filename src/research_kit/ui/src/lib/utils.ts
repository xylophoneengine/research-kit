export { cn } from "cn"

export const count = (n: number, word: string): string => `${n} ${word}${n === 1 ? "" : "s"}`;
