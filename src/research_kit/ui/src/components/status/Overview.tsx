// The page the viewer opens on (T-522, D-637): what happened since the last visit, then the
// stages on a time line, each folded to its head and one line (T-562); opened, its chapter
// (Chapter.tsx), whose last line opens its thread, the way from its decisions to the work and
// the proof. It draws what ledger/trace/ computed.
import { readSince, type Since, StripView } from "@/components/status/Strip";
import { useCallback, useEffect, useRef } from "react";
import type { Ledger } from "@/lib/types";
import { fetchStory, postVisit, type Story } from "@/lib/overview";
import { useFetched } from "@/useLedger";
import { Stages } from "@/components/status/Stages";
import { keepPlace } from "@/components/status/keepPlace";
import { LoadError } from "@/components/shared/LoadError";
import { useStored } from "@/lib/stored";

export const VISIT_MS = 60_000; // the page says it is open at most this often

// from when "What happened" tells: the last visit, or so many days back
const SINCE_KEY = "rk-ui-overview-since";

// the start of the day `days` days ago, as the server reads a time
function dayStart(days: number): string {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - days);
  return d.toISOString().replace("Z", "+00:00");
}

// The story while the overview is open. It asks for nothing before it is seen: the visit is
// posted first (that moves the stored "last visit"), then the story is read. From then on it
// follows the ledger and keeps the visit it was loaded with, so the strip does not empty
// itself on a page that stays open.
function useStory(ledger: Ledger, since: Since): { data: Story | null; error: string | null; reload: () => Promise<boolean> } {
  const visit = useRef<string | null>(null);
  const read = useCallback(async (): Promise<Story> => {
    if (since !== "visit") return fetchStory(dayStart(Number(since)));
    const s = await fetchStory(visit.current);
    visit.current = s.strip.known ? s.strip.since : "";
    return s;
  }, [since]);
  const { data, error, reload } = useFetched(read);
  const opened = useRef(false);
  useEffect(() => {
    let gone = false;
    let timer = 0;
    const seen = (): void => {
      window.clearInterval(timer);
      if (document.visibilityState !== "visible") return;
      timer = window.setInterval(() => void postVisit(), VISIT_MS);
      void postVisit().then(() => {
        if (gone || opened.current) return;
        opened.current = true;
        void reload();
      });
    };
    seen();
    document.addEventListener("visibilitychange", seen);
    return () => {
      gone = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", seen);
    };
  }, [reload]);
  useEffect(() => {
    if (opened.current) void reload();
  }, [ledger, reload]);
  return { data, error, reload };
}

// The whole width carries something: one column, the strip first, or from 88rem on (then each
// column has the 42rem that a list needs to stand as a table) the stages left and the strip
// right. There the strip stays in view beside the stages and scrolls by itself: 5rem are the
// app's header and the space above and below it. The outer box keeps the height that `hold`
// gives it, and in two columns the grid fills it, else the strip would lose its hold; an error
// stands above the grid, or it would get a part of that height.
export function Overview({ ledger }: { ledger: Ledger }) {
  const [since, putSince] = useStored(SINCE_KEY, readSince);
  const { data, error, reload } = useStory(ledger, since);
  const failed = error && <LoadError what="the status page" error={error} retry={() => void reload()} />;
  if (!data) {
    return (
      <div className="p-4 text-sm text-muted-foreground">
        {failed || <p role="status">loading...</p>}
      </div>
    );
  }
  return (
    <div ref={keepPlace} data-overview className="@container flex flex-col gap-6 p-4">
      {failed}
      <div
        data-columns
        className="grid grow grid-cols-1 content-start gap-6 @min-[88rem]:grid-cols-2 @min-[88rem]:content-stretch"
      >
        <div className="@container @min-[88rem]:sticky @min-[88rem]:top-4 @min-[88rem]:order-last @min-[88rem]:max-h-[calc(100vh-5rem)] @min-[88rem]:self-start @min-[88rem]:overflow-y-auto">
          <StripView s={data.strip} now={new Date()} since={since} onSince={putSince} />
        </div>
        <Stages data={data} ledger={ledger} />
      </div>
    </div>
  );
}
