# Stage: plan, open and run a stage

For full mode: when a stage is planned, opened or taken over, its README is written, or
something in it is run again. The rules are core AGENTS.md 3; this
page has the details. All options of a command: `rk <cmd> --help`. The end of a stage:
`rk guide close`.

## Number and names

- Plan: `rk add stage "<kind>-<topic>" --desc "<what it is for>"`. A planned stage has the
  folder `pm/stages/P-<n>-<kind>-<topic>/` and no number.
- Open: `rk stage-open S-<n> --why "<why>" --why-by user|agent --from D-<m>`. It gets the
  next free number NN, one count for all kinds, and the folder `NN-<kind>-<topic>`.
- A follow-up (`--follows S-<m>`) gets the number of that stage with a letter (`03b`). A
  stage put in between takes the next free number; an optional stage takes one only when
  it runs. Renumber nothing. Why: closed stages are cited by path.
- The session is named `<ID>_NN_<kind>_<topic>`.
- Several stages may be open at once, also of one kind; one session runs one stage.
  Opening or reopening a stage claims it for the session. `rk stage-claim S-<n>` takes one
  over, `rk stage-unclaim S-<n> --note "<why>"` pauses one.
- The stage entry in the ledger is the only record of the stage's state.

## BRIEF.md

The lead writes it when the stage opens and updates it in place, in dated "update"
sections. It holds:

- the inputs, the rules and Done when (core 3.1);
- the skill and its mode, if the kind file names one for this stage;
- the work items, the task id next to each label.

It holds no list of decisions: the ledger has them.

When the stage opens, every work item gets a task:
`rk add task "<item>" --label <stage code>/<item> --note "<deliverable and scope>" --desc "<for a human>" --ref <the stage BRIEF.md>`.
The stage code is the start of the folder name (`03`, `03b`). The owner is `lead` until the
task is handed out. Use a label only if it exists in the ledger. Why: a label that names
nothing cannot be resolved later.

## The design step in the ledger

- The spec says which goal it serves, what can go instead, where the new code belongs and
  which step cannot be undone.
- The user's yes to the spec:
  `rk add decision "<spec approved>" --owner user --desc "<for a human>" --label <stage code>/SPEC --ref <spec file> --then "<what follows>" --because "<their words>"`.
  A decision "no spec needed", which only the user takes, gets the same label.
- A revised spec: `rk supersede` on that decision (the label stays on the old one; the
  start line below stays away).
- While an open stage has none, the session start block prints `spec: S-<n> <stage> has no
  user decision labelled <stage code>/SPEC (AGENTS.md 3.3)`. No command is refused.
- With a team, the triggers in `rk guide team` say when you recommend the architect. The
  user's answer decides, not the trigger.
- Once the spec's tasks exist, name them in each decision that says `later` for it
  (`rk set D-<n> --then ...`).

## README.md of the stage

It starts with these parts, in this order: scope; provenance table (file | sha256 | role);
run log (step | command | log path | start | end | status); results; caveats; open ends;
file index, written last. It has no status line and no list of ids kept by hand:
`rk list --stage S-<n> --all` shows them.

A script of the user that the stage runs is copied to `code/`; the sha256 of the copy
stands in the provenance table.

## Running a stage again

A stage that reruns something has a run sheet in its README: the commands in order, from
the repo root, with explicit output folders, the expected outputs and the pass criteria.
Older, frozen stages keep their old commands; those hold at the commit they are pinned to.
