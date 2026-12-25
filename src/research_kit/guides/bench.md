# Benchmarks, timed and long runs, data files

For any bench, timed run or run of several hours, in any kind. The "Data files" line holds for every data
file a project writes, bench or not, unless the kind file names another format. Read
this before the first one.

- New experiment code in its own module; multi-arm experiments = packages, one module per arm, never a monolith: arms stay separately reviewable.
- Experiments import the library's public API. Local reimplementation only when no public equivalent exists, marked `# local: no <lib> equivalent (<what was searched>)` and listed in the report. The user's own formulation is always its own arm via the public API: otherwise the numbers don't measure it.
- Timing protocol: one discarded warm-up call of EVERY timed path before the timed loop (check the plot for a first-point spike); record library versions per bench; check machine power mode and stray CPU hogs before trusting absolute times; compare ratios across sessions only; timed runs strictly sequential, nothing else running beside them: absolute times drift between sessions.
- Before a run of several hours, make sure it saves its curves, metadata, command line (argv), git stamp and the sha256 of its inputs and outputs. The user starts it, unless the brief says otherwise (core 6).
- Put both arms on the SAME feasible set from the start. Check solver status/convergence before calling solver output a reference. Multimodal problems: report spread beside deltas: otherwise deltas compare different problems.
- Data files: tables as Arrow files, arrays as `.npz`, settings and metadata as `.json`, no pickle: formats must outlive the code.
- Result tables: no aggregate over directions that flip sign; every flagged row stays in the delta unless the exclusion is printed next to it: averages hide sign flips.
- Experiment prose (protocol text) lives in the bench README, not the report generator; the generator emits tables + data-derived lines + a pointer to the README at a stamped commit: prose in code drifts from the protocol.
