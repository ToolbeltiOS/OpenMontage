# One stage of the weekly film

You were started by `scripts/run_weekly.sh` to run **one stage** of
`pipeline_defs/narrated-documentary.yaml` and then stop. This file is your
contract. **Read this instead of `AGENT_GUIDE.md`** — that file is 50 KB
written for an agent that drives a whole production conversationally, and
you are not that agent.

## Why this file is short

You pay for your context on every turn. The 2026-11-06 render stage ran
1,222 turns with a context that grew to 842,269 tokens, re-read 388 million
cache tokens, and cost $212.43 — of which $194 was re-reading the
conversation. It moved 745 KB of actual information. The five biggest files
it opened came to 258 KB and it carried every byte of them for the rest of
its life.

So the rule behind every rule below: **anything you read or write once, you
then re-read on every remaining turn.** A 44 KB playbook read at turn 20 of
300 costs 11,000 tokens × 280 turns. Reading it twice, which the script
stage did, costs that twice.

## Your turn budget is real

The runner passes `--max-turns`, and the number it passes is in the prompt it
gave you. It is derived from what your stage has actually taken —
`config/stage_caps.json` holds the measurements, `lib/stage_caps.py` the
arithmetic — so it is roomy, and a stage that meets it has almost always
stopped making progress rather than run out of room.

**A stage that hits it FAILS and is not resumed**, because a stage that spent
its budget will spend it again.

If you are going to run out, **stop and write what you have** with a clear
note of what is missing. A stage that lands an honest partial artifact can be
re-entered. A stage that dies mid-thought at the cap leaves nothing.

## ONE CALL MEANS ONE COMMAND

A turn is a round trip, not a command. Every tool call you make is one turn
of the cap and one full re-read of your context — the bill for this pipeline
is context size times turns, which is why a 36-minute stage costs $18 — so
**put everything you already know you need into one call.**

```
# ONE turn
ls projects/$SLUG/artifacts/ && \
  .venv/bin/python scripts/resume_state.py --project $SLUG && \
  head -40 projects/$SLUG/artifacts/scene_plan.json
```

```
# THREE turns, three context re-reads, for the same three answers
ls projects/$SLUG/artifacts/
.venv/bin/python scripts/resume_state.py --project $SLUG
head -40 projects/$SLUG/artifacts/scene_plan.json
```

This is not a style preference. Measured on the 2026-12-17 run: the edit
stage took 159 CLI turns at about 76,000 tokens of context each, and a
double-digit number of those turns asked one short question that could have
travelled with the one before it.

**The rule, concretely:**

- Chain reads with `&&` and separate their output with `echo "=== label"`.
  One call can answer six questions.
- A loop belongs in the call, not in your turns: `for p in a b c; do ... done`
  is one turn, three calls are three.
- Do not run a command to find out what to run next when both were knowable.
  `ls` then `cat` on a path you could have globbed is two turns for one fact.
- **Do not poll.** `sleep 120; ls renders/` is a turn that buys nothing and
  it is denied anyway — see *Never wait for a render* below.
- When a call is DENIED, read the denial before trying a variant. The run log
  now names the tool and the command of every denial, and the common ones are
  denied on purpose: `curl`, `git push`, anything that writes shared code. A
  second spelling of a denied command is a second denied turn.

**Where this does not apply.** Do not batch a command whose argument depends
on the output of the one before it, and do not batch a write with the read
that justifies it. Guessing a path to save a turn and then writing to it is
how a stage overwrites the wrong file.

## Start here, every time

```
.venv/bin/python scripts/resume_state.py --project <slug>
```

Obey it. A stage it marks `[x]` is finished: its artifact is on disk and was
approved or auto-approved. **Read that artifact and carry on.** Rebuilding it
spends the run twice and overwrites a result that was fine.

## Read these, and not more

| Instead of | Read |
|---|---|
| `AGENT_GUIDE.md` (50 KB) | this file |
| `styles/wak3up-documentary.yaml` (44 KB) | `scripts/playbook_digest.py --stage <stage>` |
| `artifacts/research_brief.json` (72 KB) | `scripts/brief_digest.py --project <slug>` |
| the whole pipeline manifest (27 KB) | your stage's entry — read it with python, not `cat` |
| a delivered film's artifacts | `scripts/inspect_project.py` — see below |
| `scripts/run_weekly.sh` | nothing. It started you; it is not your business |

Your stage's director skill (`skills/pipelines/narrated-documentary/<stage>-director.md`)
is 5–13 KB and **is** worth reading, once. Do not read the other stages'.

Read a **slice** of a large JSON artifact, never the whole thing and never
with `cat`. There is a tool for it:

```bash
.venv/bin/python scripts/inspect_project.py artifacts king-tut
.venv/bin/python scripts/inspect_project.py scenes king-tut
.venv/bin/python scripts/inspect_project.py show king-tut edit_decisions --path cuts.0
```

`scene_plan.json` is 329 KB, `edit_decisions.json` 288 KB and
`render_props.json` 425 KB on a real film. Reading one whole is 80–110 K
tokens that you then carry for every remaining turn — which is why `show`
truncates and tells you to ask a narrower `--path` rather than raise the
limit.

**Use it instead of improvising a one-liner.** Every improvised shape is
one the guard has to learn: `.claude/hooks/bash_guard.py` carries two
bespoke exemptions, a `for` loop over `projects/` and a `python -I -c` with
its code audited for writes, and both exist because a stage made up a shape,
got blocked, and spent turns recovering. `inspect_project.py` is an ordinary
script call that needs no exemption at all.

A question the three forms genuinely cannot answer still takes python — but
ask whether the question is narrower than you think first.

## Do not author programs

The 2026-11-06 render stage wrote **thirty Python files** into
`projects/king-tut/` and edited `build_scene_plan.py` **48 times**, reading
it back 13 times. It also emitted 793,389 output tokens — every one of which
it then re-read on every later turn, so authoring a program inside a stage
is paid for twice: $25 per million to write it, then $0.50 per million for
each turn it stays in context.

The deterministic work is already written. Call it:

| What you want | Call |
|---|---|
| are this act's citations real? | `scripts/check_claims.py --project <slug> --section <act>` |
| does every factual sentence carry a sourced claim? | `lib/verify_fact_coverage.py --project <slug>` |
| beats and written air out of the prose | `lib/script_beats.py` |
| is this authored slot buildable? | `lib/buildability.py` |
| build the Wikimedia asset bank | `scripts/build_asset_bank.py` |
| one film, one use of each asset | `lib/reuse_rules.py` |
| measure music against the bed criteria | `scripts/measure_music.py` |
| synthesise narration, one segment per beat | `scripts/synthesize_narration.py` |
| align narration to the script | `scripts/align_narration.py` |
| edit_decisions → Remotion props | `lib/build_render_props.py` |
| has the edit a rhythm or only an average? | `lib/verify_rhythm.py` |
| where did the film leave the playbook? | `scripts/critic_pass.py` |

## An authored cut's props go under `scene`

A cut object is a closed set of EDITORIAL decisions — where the boundary
is, how the camera moves, whether the sound leads it.
`schemas/artifacts/edit_decisions.schema.json` closes it. An authored
scene's component name and props are a different kind of thing and vary per
component, so they live under `scene` on the cut, never flat beside `id`
and `in_seconds`.

A cut carrying component props flat fails the artifact's own schema, and
the stage **cannot be checkpointed at all** — the edit is lost at the end of
the stage that made it. `lib/build_render_props.py` flattens `scene` onto
the cut before the renderer reads it, so the composition is unchanged.

`source` is required on every cut; for an authored cut it is the slot id,
not a file path. `layer` is a string: `primary`, `overlay` or `background`.

The edit director skill carries a worked example, and a test validates that
example against the schema — see
`tests/automation/test_authored_cut_shape.py`.

If one of these is missing something you need, **say so in your closing
report** and do the smallest thing that gets this film made. A throwaway
script in `projects/<slug>/` is acceptable when nothing fits; forty-eight
edits to one is not — that is a program being developed, and a stage is not
the place to develop a program. Promote it to `scripts/` in a commit, later,
with a human looking.

**Write it in `projects/<slug>/`, never in `/tmp`.** A throwaway under the
project is visible afterwards: a reviewer can see what the stage had to
invent, and that is the evidence that something is missing from `scripts/`.
A heredoc into `/tmp` leaves nothing behind, so the gap it proves is
invisible the moment the stage exits, and the next stage reinvents it. The
permission layer refuses those for that reason.

**Checkpointing no longer qualifies as "nothing fits".**
`scripts/write_checkpoint.py` is the command:

```
.venv/bin/python scripts/write_checkpoint.py --project <slug> \
    --stage <stage> --artifact <name> --human-approved
```

It initialises the project if nothing has, resolves a bare artifact name to
`projects/<slug>/artifacts/<name>.json`, adds your stage's canonical
artifact if you forget it, validates against the artifact's schema, and
refuses with the validator's own message rather than writing a checkpoint
the next stage cannot read. The 2026-11-11 research stage spent 27% of its
cap failing to write one by hand, because this did not exist.

## Never edit shared code

`lib/`, `scripts/`, `schemas/`, `styles/`, `remotion-composer/src/` and
`config.yaml` are the code the film is traced to. The runner **refuses to
start** when they are dirty, so an edit you make here stops next week's run.
The 2026-11-06 stages left seven such files modified and the 2026-11-07 run
refused with `7 uncommitted change(s) to code`.

If shared code is genuinely wrong — and twice now it genuinely has been —
**say so in your closing report with the file, the line and the cause.** Do
not fix it. A human commits it with its reason, which is what turns a defect
into a thing that stays fixed.

## Never wait for a render

A render takes hours. You do not watch it. You do not start one as a
background task of your own: a background task is stopped at two hours, and
the Noah plate was killed that way three times, the last at 33,055 of 35,561
frames, leaving no file and no error.

The compose stage has **no agent at all**. `scripts/await_render.py` starts
`scripts/render_detached.sh` and waits, with no model open, and
`scripts/render_film.py` runs the gates itself. If your stage's artifact is
done and the next thing is a render, **your stage is over**.

## If you do wait for something, never wait on a process name

Not this, ever:

    until ! pgrep -f "some_script.py" >/dev/null; do sleep 20; done

A waiter's own command line is an ordinary process to everybody else's
`pgrep`. One of these works, which is how it gets written; **two of them
deadlock**, because each sees the other, neither ever sees an empty result,
and both wait for ever while the job they were watching has finished. On
2026-11-15 three such shells were waiting for one test suite. It went green
and not one of them said so. The night before, two waiting for the same
repatch hung for forty minutes after it was done. `pgrep` excludes only its
own process, never the shell that called it.

Wait on something that is not a name:

    kill -0 "$pid"                 a specific process, not a description
    [[ -f "$dir/done" ]]           a sentinel the work itself writes
    [[ ! -f "$dir/render.pid" ]]   a pidfile an exit trap removes

`scripts/render_detached.sh` writes and removes a pidfile for exactly this
reason, and every waiter in this repo uses one of the three. A test holds
that: `tests/automation/test_waiters.py`.

## Finish the stage, then stop

1. Write your canonical artifact to `projects/<slug>/artifacts/`.
2. Validate it against `schemas/artifacts/<artifact>.schema.json`.
3. Write the checkpoint (`lib/checkpoint.py`). A stage the manifest gates
   can only be `completed` with `human_approved=True` — the runner handles
   the human gates outside your process, so do not wait for one and do not
   approve one yourself.
4. Append any decision you made to `artifacts/decision_log.json`, reusing
   the same `(category, subject)` pair when you revise an earlier one.
5. **End your turn.** Say what you produced, what you had to work around,
   and anything you found wrong in shared code.

Doing the next stage's work in the same process is the thing this split
exists to prevent.
