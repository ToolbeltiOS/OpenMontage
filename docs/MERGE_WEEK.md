# Merge week — what is owed, in order

Items deferred deliberately, each with the evidence that it is real. A thing
on this list is not a nice-to-have: every one of them has already cost a
film, a stage, or a figure nobody can recover.

Order is by how often the defect has recurred, not by how hard the fix is.

---

## 1. A stage that is killed must still say what it did

**[`STAGE_RESULT_RECORD.md`](STAGE_RESULT_RECORD.md) — SIXTH occurrence, and
first on this list because of it.**

| date | stage | lost |
|---|---|---|
| 2026-11-11 | assets | turns, cost, stop reason |
| 2026-11-13 | assets | turns, cost, stop reason |
| 2026-11-20 | assets | turns, cost, stop reason |
| 2026-11-27 | script | a whole hour, and ~$19 of it unmeasured |
| 2026-12-16 | scene_plan | 21.5s and the $0.598 it cost |
| 2026-12-16 | assets | a full 60-minute wall cap |

Three fixes have been applied to the grace period and the hole is still
open, because the grace period is the wrong lever: `claude -p
--output-format json` writes its result to stdout once, at the end of a
clean run, and has no partial form. The figures are not gone — the CLI
flushes a `cost-state` record into its session transcript on the way out
even when signalled. Pass a generated `--session-id`, fall back to that
transcript when stdout is empty, tag it `source: "transcript"`. The control
kills a stage on purpose and asserts the precondition — that `$base.json`
**is** 0 bytes — which none of the three earlier fixes had, and which is how
the same hole survived all three.

---

## 2. The fingerprint check is bypassed by the branch above it

Found 2026-12-16 on the bakumatsu assets stage, which hit its wall cap
having checkpointed `completed` twenty-four minutes earlier.

`claude_stage`'s WALL_CLOCK decision asks `stage_finished_anyway` FIRST, and
that function asks `resume_state.py --is-done`, which reads the checkpoint's
status and whether the artifact exists. It does not compare fingerprints. So
when it answers yes, `reconcile_stage` — the step whose entire purpose is to
catch a checkpoint that no longer describes the artifact the next stage will
read — never runs.

Measured on the real case:

    asset_manifest   recorded   44422B  live   44422B  MATCHES
    asset_bank       recorded   88694B  live  109260B  STALE
    bed_intake       recorded    2349B  live    2349B  MATCHES

The staleness was in the safe direction — the stage kept building for 24
minutes after checkpointing and the bank only grew, so the edit stage read a
more complete file than the checkpoint promised. That is luck, not design. A
stage that truncated, emptied or corrupted an artifact after checkpointing
would produce exactly the same `stage_finished_anyway` answer and the run
would carry on.

This is run #5's second defect — the assets checkpoint written at 21:33 and
believed while the stage wrote for 33 more minutes — with the fix for it
present in the tree and unreachable on this path.

Fix: ask the reconciler FIRST, or have `stage_finished_anyway` compare the
fingerprints before it answers. The control is a stage that checkpoints
`completed`, then truncates its own artifact, then overruns: the run must
stop. It currently does not.

---

## 3. A blocking `plate-dropout` gate with an injected-frame control

`lib/verify_plate_dropout.py` exists and `scripts/render_film.py` calls it.
`scripts/run_weekly.sh` does not, so it is advisory in the one place that
decides whether a film ships. Film #1 was published with eight unpainted
frames and the only reason they were ever found is that a splice went
looking for something else; film #1 also has a real one-frame dropout at
index 32,992 from a second path still unfound.

Frame order cannot see this class — it compares the delivered film to the
PLATE, and the dropout is *in* the plate — so the gate needs its own control:
inject a known blank frame and assert the gate fails on it. Also `-vsync 0`
on every scan decode.

---

## 4. `in_seconds` / `out_seconds` mean two different things

In `edit_decisions.json` a cut's `in_seconds` and `out_seconds` are points
**inside its source clip**. In `render_props.json` the same two key names are
**positions on the film timeline**. `lib/build_render_props.py` converts
between them, correctly, and nothing says so anywhere near either file.

Measured on bakumatsu, 2026-12-16: all 151 cuts in the EDL read
`in_seconds: 0.0` with `out_seconds` from 1.8 to 19.8 — every cut starting at
the head of its source, with hold durations. Read as timeline positions that
is a 19.8-second film, and the file's own `total_duration_seconds` says
1279.3. A reader who checks the span before the total concludes the edit is
catastrophically wrong; I did, on this film, and had to retract it.

It is also load-bearing in one direction: `lib/buildability.frame_span` and
`check_narration_relay` treat those keys as timeline positions, which is
right for `render_props.json` and would be silently wrong against the EDL.
Nothing stops the next reader pointing either at the other file.

Fix: rename them in the EDL to `source_in_seconds` / `source_out_seconds`,
or — cheaper and enough — state the semantics in both schemas and refuse a
cut whose `in_seconds` exceeds `total_duration_seconds`, which is the
cross-check that distinguishes the two readings without renaming anything.

---

## 5. `resume_state.py` contradicts itself

Found 2026-12-16 on the bakumatsu assets re-run. `state()` checks the
artifact and reported:

    [ ] assets   checkpoint says completed but the artifact is MISSING — redo it

and two lines later `get_next_stage()`, which trusts the checkpoint, said:

    Start at: edit

No harm done, because the runner dispatches on `--is-done`, which is the
artifact-checking one. But every stage is told to run `resume_state.py` and
obey it, so it would have told the assets stage to start at edit and build
an edit on a bank that is 7 of 11 subjects. This is the run #5 defect — the
checkpoint believed over the artifact — in a third form.

---

## 6. Two lists describe the assets stage's output

    lib/checkpoint.STAGE_OUTPUTS["assets"]  -> asset_manifest.json, bed_intake.json
    resume_state.STAGE_ARTIFACT["assets"]   -> asset_bank.json

So the reconciler and the resume check different files, and `asset_bank.json`
— the artifact the edit stage cannot work without — is in neither the
reconciler's list nor its schema directory. The same shape as
`probe_bank_categories.py` vs `build_asset_bank.py` reading one spec two
ways, fixed 2026-12-16: two readers of one thing disagreeing about its shape.

---

## 7. Cut the `node_modules` symlink — **the check is in, the link is gone**

Kept here as a closed item until somebody confirms it on a fresh clone. The
start check `run_weekly.sh` refuses on a symlinked or partial
`remotion-composer/node_modules` is live, and the runner's is now a real
directory (159 entries, 2026-11-09), not the 733 MB link into the dev
checkout that silently decided which renderer every film was rendered with.
Nothing to do unless the check ever fires.
