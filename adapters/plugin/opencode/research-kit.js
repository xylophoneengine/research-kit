// research-kit plugin for opencode 2.5.1 and later (V2 form, 0.3.4 W1). It holds no
// guard rule: every hook hands opencode's input to rk's launcher (../hooks/rk-hook.sh,
// which runs `rk hook <event>`) and maps the answer: deny -> throw, ask -> opencode's
// approval prompt, start block and a turn's texts -> one instructions entry of the
// session each (opencode 2.6.6 drops what a context hook adds to a request). A launcher
// failure, timeout or unreadable answer lets the call through with one log line. node:
// builtins only; launcher calls are async, as the plugin runs inside opencode's
// background service, shared by every directory.
import { execFile } from "node:child_process";
import { existsSync, realpathSync } from "node:fs";
import { delimiter, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const LAUNCHER = join(
  dirname(realpathSync(fileURLToPath(import.meta.url))), "..", "hooks", "rk-hook.sh",
);
const ROOT = dirname(dirname(LAUNCHER)); // the plugin folder; the version line reads it
const TIMEOUT_MS = 30000; // the hooks files' value
const WRITE_MS = 3000; // an instructions entry is one local write, done in no time
// the session's instructions entries; the user sees "Instructions updated: api/<key>"
const KEY = "research-kit"; // the start block
const NOTES = "research-kit-notes"; // the turn's texts
// per directory, shared by its loads (D-498): `loads`, a stack of load tokens (a reload
// or a second copy, global plus project, pushes; the top one answers, the others stand
// down; a dispose removes only its own), and `asks`, the remembered asks, so the load
// that answers `evaluate` sees an ask any load remembered
// bump the key's version with any change of this global's shape
const DIRS = (globalThis[Symbol.for("research-kit.opencode.v1")] ??= new Map());

const log = (msg) => console.error(`[research-kit] ${msg}`);
const tell = (notice) => `Tell the user: ${notice}`;

// Git's bash on Windows, "" when there is none: Git's usual install puts only Git\cmd on
// PATH, so a plain "bash" there is WSL's or none. The variable is Claude Code's
function gitBash() {
  const { CLAUDE_CODE_GIT_BASH_PATH: named, PATH = "" } = process.env;
  if (named && existsSync(named)) return named;
  for (const dir of PATH.split(delimiter)) {
    if (!dir || !existsSync(join(dir, "git.exe"))) continue;
    for (let d = dir; d !== dirname(d); d = dirname(d)) {
      const exe = join(d, "bin", "bash.exe");
      if (existsSync(exe)) return exe;
    }
  }
  return "";
}

// stdout of `bash rk-hook.sh <event>` with stdin as JSON, run in `cwd`; "" on failure
function run(event, stdin, cwd) {
  const bash = process.platform === "win32" ? gitBash() : "bash";
  const off = bash ? "" : ". rk's guards are off: no bash of Git for Windows found by git "
    + "on PATH; install it or set CLAUDE_CODE_GIT_BASH_PATH to its bash.exe";
  return new Promise((resolve) => {
    const env = { ...process.env, RK_HARNESS: "opencode", RK_PLUGIN_ROOT: ROOT };
    // windowsHide: else each call may flash a console window on Windows
    const opts = { cwd, env, timeout: TIMEOUT_MS, maxBuffer: 1 << 20, windowsHide: true };
    const child = execFile(bash || "bash", [LAUNCHER, event], opts, (err, stdout) => {
      if (!err) return resolve(stdout);
      const why = err.killed ? "timed out" : err.signal ?? `exit ${err.code}`;
      log(`rk-hook.sh ${event} failed (${why}); the call goes through${off}`);
      resolve("");
    });
    child.stdin?.on("error", () => {}); // the launcher ended early: its exit decides
    child.stdin?.end(JSON.stringify(stdin));
  });
}

// the launcher's answer: hook JSON (first character "{") or plain text (context)
function parse(out) {
  const r = { decision: "", reason: "", context: "", notice: "" };
  const text = out.trim();
  if (!text.startsWith("{")) {
    r.context = text;
    return r;
  }
  let j;
  try {
    j = JSON.parse(text);
  } catch {
    log(`unreadable rk-hook.sh answer; the call goes through: ${text.slice(0, 80)}`);
    return r;
  }
  const h = j.hookSpecificOutput ?? {};
  if (h.permissionDecision === "deny" || h.permissionDecision === "ask") {
    r.decision = h.permissionDecision;
    r.reason = String(h.permissionDecisionReason ?? "");
  }
  if (typeof h.additionalContext === "string") r.context = h.additionalContext.trim();
  if (typeof j.systemMessage === "string") r.notice = j.systemMessage.trim();
  if (r.notice) log(r.notice); // rk missing or hung: the plugin log has it too
  return r;
}

async function setup(ctx) {
  const dir = ctx.location.directory;
  const token = Symbol(dir);
  if (!DIRS.has(dir)) DIRS.set(dir, { loads: [], asks: new Map() });
  const { loads, asks } = DIRS.get(dir); // asks: tool call id -> {sessionID, reason}
  loads.push(token);
  const mine = () => loads.at(-1) === token;
  // every hook of this load answers only while it is the directory's newest load
  const on = (domain, name, cb) =>
    ctx[domain].hook(name, async (e) => (mine() ? cb(e) : undefined));
  // ponytail: per-session state lives as long as the service; a cap if it ever matters
  // sessionID -> {child, seen, turn, pointer, pending, written}; pointer: the texts
  // after the last compact, pending: the next prompt's turn has them too
  const sessions = new Map();
  const state = (sid) => {
    if (!sessions.has(sid)) {
      sessions.set(sid, {
        child: undefined, seen: false, turn: [], pointer: [], pending: false,
        written: Promise.resolve(),
      });
    }
    return sessions.get(sid);
  };
  const said = (r) => [r.context, r.notice && tell(r.notice)].filter(Boolean);
  const add = (s, texts) => { // onto the turn's texts, each once per turn
    for (const t of texts) if (t && !s.turn.includes(t)) s.turn.push(t);
  };
  // one instructions entry of the session, "" removes it. It never throws and waits
  // WRITE_MS at most: a prompt or a call goes on without the text, with one log line;
  // `late` runs when a write lands after that
  const write = async (sid, key, value, late = () => {}) => {
    let timer;
    try {
      const { entry } = ctx.session.instructions;
      const at = { sessionID: sid, key };
      const done = value ? entry.put({ ...at, value }) : entry.remove(at);
      await Promise.race([done, new Promise((_, fail) => {
        timer = setTimeout(() => {
          fail(new Error(`no answer in ${WRITE_MS} ms`));
          done.then(late, () => {});
        }, WRITE_MS);
      })]);
    } catch (err) {
      log(`entry ${key} of ${sid} not written: ${err}`);
    } finally {
      clearTimeout(timer);
    }
  };
  // the turn's texts into the session's notes entry, which stands until it changes; no
  // text removes it, so an old lookup is not read as one for the new prompt. The same
  // value again, or a removal of none, changes nothing and shows the user no line. One
  // write after the other, each with the texts of its moment: the newest wins, over one
  // that lands late too
  const show = (sid) => {
    const s = state(sid);
    s.written = s.written.then(
      () => write(sid, NOTES, s.turn.join("\n\n"), () => show(sid)));
    return s.written;
  };
  const head = (name, sid) => ({ hook_event_name: name, session_id: sid, cwd: dir });

  // {parentID, agent} for a child, null for a lead; a failed lookup is not kept
  const childOf = async (sid) => {
    const s = state(sid);
    if (s.child === undefined) {
      try {
        const info = await ctx.session.get({ sessionID: sid });
        const p = info?.parentID;
        s.child = p ? { parentID: p, agent: info.agent } : null;
      } catch (err) {
        log(`session lookup of ${sid} failed, taken as a lead: ${err}`);
        return null;
      }
    }
    return s.child;
  };

  // the start block into the session's instructions entry; its notice, if any
  const begin = async (sid) => {
    state(sid).seen = true;
    const stdin = { ...head("SessionStart", sid), source: "startup" };
    const r = parse(await run("start", stdin, dir));
    if (r.context) await write(sid, KEY, r.context);
    return r.notice ? [tell(r.notice)] : [];
  };

  await on("tool", "execute.before", async (e) => {
    let r;
    try {
      const sid = e.sessionID;
      const child = await childOf(sid);
      const stdin = head("PreToolUse", sid); // key order as the fixture (D2)
      if (child) { // parent_session_id: the lead of its session record (DB-265)
        Object.assign(stdin, {
          agent_id: sid, agent_type: child.agent, parent_session_id: child.parentID,
        });
      }
      stdin.tool_name = e.tool;
      stdin.tool_input = e.input;
      stdin.codemode = e.codemode === true;
      r = parse(await run("pre-tool", stdin, dir));
      if (r.decision === "ask") asks.set(e.id, { sessionID: sid, reason: r.reason });
      const texts = said(r);
      add(state(sid), texts);
      if (texts.length) await show(sid);
    } catch (err) {
      log(`tool execute.before: ${err}`);
      return;
    }
    if (r.decision === "deny") throw new Error(r.reason);
  });

  await on("tool", "execute.after", async (e) => {
    asks.delete(e?.id);
  });

  // a remembered ask turns the effect into ask, once; a deny stays a deny
  await on("permission", "evaluate", async (e) => {
    try {
      const id = e.source?.id;
      const a = asks.get(id);
      if (a && e.effect !== "deny") {
        e.effect = "ask";
        e.message = a.reason;
      }
      asks.delete(id);
    } catch (err) {
      log(`permission evaluate: ${err}`);
    }
  });

  // a prompt starts a new turn: the last turn's texts and remembered asks go
  await on("session", "prompt", async (e) => {
    try {
      const sid = e.sessionID;
      const child = await childOf(sid);
      const s = state(sid);
      for (const [id, a] of asks) if (a.sessionID === sid) asks.delete(id);
      if (child) { // a child gets no start block and no recall
        s.turn = [];
        await show(sid);
        return;
      }
      const notes = s.seen ? [] : await begin(sid);
      const stdin = { ...head("UserPromptSubmit", sid), prompt: e.prompt?.text ?? "" };
      const p = parse(await run("prompt", stdin, dir));
      if (!s.pending) s.pointer = [];
      s.pending = false;
      s.turn = [];
      add(s, [...s.pointer, ...notes, ...said(p)]);
      await show(sid);
    } catch (err) {
      log(`session prompt: ${err}`);
    }
  });

  // pre-compact writes the state file; opencode's summary ignores lines added to the
  // compaction request (3 of 3 compactions, C8), so nothing it prints is pushed
  await on("session", "compaction", async (e) => {
    try {
      if (await childOf(e.sessionID)) return;
      await run("pre-compact", head("PreCompact", e.sessionID), dir);
    } catch (err) {
      log(`session compaction: ${err}`);
    }
  });

  // after a compaction, also one in the middle of a turn: the pointer leads the notes
  // until the next prompt's turn has run; a fresh start block rewrites its entry. The
  // event stream may carry other directories' events: only this directory's count.
  const ac = new AbortController();
  (async () => {
    for await (const ev of ctx.event.subscribe({ signal: ac.signal })) {
      try {
        if (!mine() || ev?.type !== "session.compaction.ended") continue;
        if (ev.location?.directory !== dir) continue;
        const sid = ev.data?.sessionID;
        if (!sid || (await childOf(sid))) continue;
        const s = state(sid);
        // reason: "auto" or "manual"; the hook before the compact does not get it
        const stdin = { ...head("SessionStart", sid), source: "compact",
          trigger: ev.data.reason };
        const p = parse(await run("post-compact", stdin, dir));
        const pointer = [...said(p), ...await begin(sid)];
        // in one step after both waits: a prompt or a call may have come meanwhile, and
        // its texts stay, behind the new pointer in place of the last one
        const rest = s.turn.filter((t) => !s.pointer.includes(t));
        Object.assign(s, { pointer, pending: true, turn: [] });
        add(s, [...pointer, ...rest]);
        await show(sid);
      } catch (err) {
        log(`session.compaction.ended: ${err}`);
      }
    }
  })().catch((err) => {
    if (!ac.signal.aborted) log(`event stream ended: ${err}`);
  });

  return async () => {
    ac.abort();
    const i = loads.indexOf(token);
    if (i >= 0) loads.splice(i, 1);
    if (!loads.length && DIRS.get(dir)?.loads === loads) DIRS.delete(dir);
  };
}

export default { id: "research-kit", setup };
