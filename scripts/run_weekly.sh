#!/usr/bin/env bash
# The weekly documentary, end to end, unattended except for one approval.
#
# WHAT THIS IS
#   Friday 19:00 a launchd agent runs this. It picks a topic, hands the brief
#   to `claude -p` against this repository, and waits at the script gate for a
#   human. Everything after the gate is mechanical and already gated by a
#   measurement, so it runs through the night and schedules Monday 09:00.
#
# WHAT IT WILL NOT DO
#   Retry a render. A render that failed failed for a reason, and a second
#   twenty-minute attempt at 4am buries the reason under another log. It
#   fails, says so on Telegram, and stops.
#
#   Hold a model open while a render runs. The 2026-11-06 render stage was
#   one `claude -p` agent told to start the render detached and then poll
#   for it. It polled for 2h45m across 1,222 turns, re-read 388 million
#   cache tokens and cost $212.43 — $194 of that re-reading its own
#   conversation — to move 745 KB of tool output, and then hit the five-hour
#   usage window one minute after the audio mix finished. Nothing in those
#   turns needed a language model: it ran `ls -lt`, tailed a log and waited.
#   The compose stage now has NO AGENT: scripts/await_render.py starts the
#   render and waits, and scripts/render_film.py runs the gates itself.
#
#   Abandon a half-made film. A run that dies after the human script gate
#   has spent the only scarce thing in this pipeline, which is a person's
#   attention. An unfinished film is finished before a new one is started —
#   and because the topic picker excludes any subject with a directory under
#   projects/, re-firing without this would have picked a NEW topic and left
#   the approved King Tut film unmade.
#
#   Run twice. A lock file holds the whole run; a second invocation exits
#   rather than queueing, because two renders on one Mac is neither.
#
#   Continue past a stage error. Every stage's exit code is checked.
#
# USAGE
#   scripts/run_weekly.sh                 # finish an unfinished film, else
#                                         # pick a topic and run
#   scripts/run_weekly.sh --resume <slug> # finish this film, from its
#                                         # checkpoints
#   scripts/run_weekly.sh --new           # start a new film even if one is
#                                         # unfinished
#   scripts/run_weekly.sh --brief <path>  # use this brief instead
#   scripts/run_weekly.sh --dry-run       # prove the hand-offs, render nothing
#   scripts/run_weekly.sh --preflight     # check what Friday needs and say so
#                                         # on Telegram. Picks no topic, opens
#                                         # no model, takes no lock, renders
#                                         # nothing. Thursday 21:00 by launchd.
#   RUN_WEEKLY_SMOKE=1 scripts/run_weekly.sh
#                                         # prove the LAUNCHD path, spend nothing
#
# SMOKE MODE
#   --dry-run proves the hand-offs between the stages. It does not prove the
#   thing that actually goes wrong with a scheduled job: whether launchd runs
#   the script at all, with the right environment, writing where it should.
#   The agent's plist pointed at a file that did not exist for three days and
#   nothing noticed, because nothing had ever made launchd try.
#
#   RUN_WEEKLY_SMOKE=1 runs the real path — the launchd entry, the lock file,
#   the log rotation, the topic pick, Telegram — and stops at the script gate
#   without calling `claude -p` and without rendering. It costs nothing and it
#   is the only thing that exercises the plist.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$REPO/.venv/bin/python"
DATE="$(date +%Y-%m-%d)"
LOGDIR="$REPO/logs/$DATE"
LOCK="$REPO/.weekly.lock"
BRIEF=""
RESUME=""
NEW_FILM=0
DRY_RUN=0
PREFLIGHT=0
REMIND=0
GATE_HOURS="${GATE_HOURS:-12}"
#: The names gate's window. The same length as the illustration gate's and
#: for the same reason: it never blocks, so the window is how long an answer
#: is useful for rather than how long the film waits. Synthesis is hours
#: after the script gate, so a reply inside this window still lands in time.
NAMES_GATE_HOURS="${NAMES_GATE_HOURS:-2}"

#: The illustration gate's window. Shorter than the script gate's because
#: nothing waits on it: at the end of it the unanswered pictures fall back
#: and the film renders.
ILLUSTRATION_GATE_HOURS="${ILLUSTRATION_GATE_HOURS:-2}"
SMOKE="${RUN_WEEKLY_SMOKE:-0}"

#: The fact gate's proper-noun detector. spaCy + en_core_web_sm, installed
#: 2026-10-26. The `capitalisation` substitute remains in the gate for a
#: machine without the model, but nothing reaches for it by default any more.
FACT_BACKEND="${FACT_BACKEND:-spacy}"

#: How many times a stage may be resumed after a usage limit before the run
#: fails loudly. The owner's number, 2026-10-24.
#:
#: IT WAS NEVER DEFINED. `claude_stage` used it four times and nothing set it.
#:
#: Measured, under `set -u` an unbound name in `(( ))` ABORTS THE SHELL: the
#: error prints, neither branch of the `if` runs, nothing after it runs — and
#: the exit status is 0. So the first usage limit would have killed the whole
#: weekly run, with no `fail()`, no Telegram, no "giving up", and a launchd
#: job that looks like it succeeded. Silent, and indistinguishable from a
#: clean finish.
#:
#: Every part of that was written and reviewed; none of it had ever run. The
#: test that was supposed to hold the cap asserted only that the STRING
#: "MAX_RESUMES" appeared in the file.
MAX_RESUMES="${MAX_RESUMES:-6}"

#: WALL-CLOCK CAPS PER STAGE, IN MINUTES. These are the real guard. The SDK
#: turn caps above are kept only as a runaway stop.
#:
#: WHY: SDK TURNS AND WORK ARE UNRELATED, measured on 2026-11-11. The script
#: stage did the most work of any stage that day — 209 transcript turns, 32
#: minutes, $18.86 — inside 15 of its 120 SDK turns. The proposal stage blew
#: its cap of 25 on 50 transcript turns and $2.91. The transcript-to-SDK
#: ratio across four stages ran from 1.6 to 13.9, so a cap in SDK turns is
#: close to unrelated to either cost or effort, and no amount of measuring
#: will make it track them.
#:
#: Cost tracks TIME, because a `claude -p` stage re-reads its context every
#: turn and the bill is context times turns. 32 minutes bought $18.86; 9
#: minutes bought $2.91. A wall clock is therefore the honest budget, and it
#: is also the thing that matters on a Friday night: a stage that has not
#: finished in an hour is not about to.
#:
#: A CAP IS A RUNAWAY STOP, NOT A BUDGET — owner's ruling 2026-12-17, after
#: an audit that found five cap raises by hand across three films and one
#: film stalled nineteen days behind a script stage that was CONVERGING when
#: the wall cap took it.
#:
#: THE RULE IS IN TWO PHASES — owner's revision, 2026-12-17, the same day:
#:
#:   2 x the longest COMPLETED run, never below the cap already in force,
#:   UNTIL the stage has three completed samples — then 1.5 x the largest
#:   of those, with no floor.
#:
#: One or two samples cannot tell a slow stage from a stuck one, so the
#: provisional cap is generous and only ever rises; three samples can, so
#: the settled cap is tight and is allowed to fall. The floor is what stops
#: a cap ratcheting DOWN on a single short run, which is how a runaway stop
#: turns back into a budget.
#:
#: WHERE EACH NUMBER COMES FROM, after the 2026-12-17 rehearsal:
#:
#:   stage       cap  samples  from
#:   research     40  2        2 x 19m17s
#:   proposal     20  2        2 x 9m59s
#:   script      110  2        2 x 55m (the Hiroshima script)
#:   scene_plan   45  1        2 x 21m46s — it was KILLED at 35 this run
#:   assets      115  3        1.5 x 1h14m — the only SETTLED cap
#:   edit         75  1        2 x 36m58s
#:   notes         5  1        2 x 52s — a stop where there was none
#:
#: THE OLD KILLED-AT-WALL FLOOR IS GONE, subsumed: a stage can only be
#: killed AT its cap, so the cap in force is already that figure.
#:
#: The measurements and where each came from are in config/stage_caps.json;
#: lib/stage_caps.py does the arithmetic; and
#: tests/automation/test_caps_are_measured.py refuses a default here that
#: does not equal the derivation. Change the measurement, not the number.
#:
#: EVERY MODEL STAGE IS NOW WALL-CAPPED. `notes` was the exception because
#: it edits one file; the rehearsal measured it at 52 seconds, and a notes
#: stage that hangs holds the whole film behind the script gate.
WALL_RESEARCH="${WALL_RESEARCH:-40}"
WALL_PROPOSAL="${WALL_PROPOSAL:-20}"
WALL_SCRIPT="${WALL_SCRIPT:-110}"
WALL_SCENE_PLAN="${WALL_SCENE_PLAN:-45}"
WALL_ASSETS="${WALL_ASSETS:-115}"
WALL_EDIT="${WALL_EDIT:-75}"
WALL_NOTES="${WALL_NOTES:-5}"

#: HOW MANY TURNS EACH MODEL STAGE MAY TAKE. A `claude -p` stage pays for
#: its whole context on every turn, so its cost is the context size times
#: the turn count — quadratic in turns, not linear. Measured on the
#: 2026-11-06 render stage: 1,222 turns, context grown to 842,269 tokens,
#: 388M cache-read tokens, $212.43. The same work in four capped stages
#: starts each one from an empty context, so the quadratic restarts four
#: times instead of running once to 1,222.
#:
#: A stage that hits its cap FAILS and is not resumed: a stage given a
#: budget will spend it again. It says which cap it hit and how to raise it,
#: so a cap set too tight is a one-line fix and not a dead week.
#:
#: For reference, what the uncapped 2026-11-06 stage actually spent (tool
#: calls, scaled to turns at the measured 1.68 turns per call): scene plan
#: ~275, audio ~203, edit decisions ~113, asset bank ~99. These caps are
#: deliberately tighter than that, because most of those turns were a loop
#: — 48 edits to one agent-authored build_scene_plan.py, read back 13 times
#: — and docs/STAGE_CONTRACT.md now tells the stage not to author programs.
#: ── EVERYTHING FROM HERE TO THE CAPS THEMSELVES IS HISTORY ──────────────
#:
#: SUPERSEDED 2026-12-17. The derivations below ("plus a third", "41 + a
#: third = 55", "assets NOT RE-MEASURED AND LEFT AT 30") produced BUDGETS,
#: and the audit showed what that cost: three of five stages finished at or
#: over their cap, five caps were raised by hand across three films, and one
#: film stalled nineteen days behind a script stage that was converging when
#: the wall cap took it.
#:
#: The live rule is 2x the largest measurement for turns and 1.5x the
#: longest completed run for the wall, derived by lib/stage_caps.py from
#: config/stage_caps.json. THE MEASUREMENTS BELOW ARE STILL EVIDENCE and
#: are what that file was rebuilt from — the first version of it read only
#: the two most recent runs and so understated research, edit and
#: scene_plan, and wrongly called the script stage unmeasured when three of
#: its runs had completed. Kept here, labelled, rather than deleted.
#:
#: RESEARCH, PROPOSAL AND SCRIPT ARE THREE STAGES AND THREE CAPS.
#:
#: They were one stage with one cap of 60, and the 2026-11-11 rehearsal
#: showed where that went: research took transcript turns 7–34, the proposal
#: 36–66, the script was first written at turn 77, and the cap landed at 61
#: SDK turns with the cold open and act 1 done and acts 2–4 empty. The lint
#: loop — the thing the cap was suspected of — cost 8 turns of 99.
#:
#: THESE CAPS ARE IN SDK TURNS, WHICH IS WHAT --max-turns COUNTS, AND THE
#: FIRST DERIVATION OF THEM WAS WRONG BECAUSE IT USED TRANSCRIPT TURNS.
#: The two are not the same number: the 2026-11-11 script run was 99
#: transcript turns to 61 SDK, and the research run 62 to 31. A ratio of
#: 1.6 to 2.0, so a cap derived from transcript indices is about half what
#: its author intended. `scripts/stage_usage.py` reports both, as `turns`
#: and `turns_reported`.
#:
#: Re-derived in SDK turns from the 2026-11-11 runs, and NOT RAISED:
#:
#:   research  40, AND THAT LAST STEP IS A MARGIN DECISION, NOT A
#:             DERIVATION. The measurement said ~24 SDK turns of real work
#:             (33 sourced data points by transcript turn 44 of 62, with 27%
#:             of the stage then lost to a checkpoint it could not write).
#:             With scripts/write_checkpoint.py that stage finished at SDK
#:             29 of 30 — one turn of margin. Research cost depends on the
#:             TOPIC: how many sources exist, how many disagree, how many
#:             URLs resolve. One turn is too thin for an unattended Friday,
#:             so the owner raised it to 40 on 2026-11-11 to buy margin.
#:             The derivation did not change; the margin did.
#:   script    ~13 SDK turns per section measured over the two sections the
#:             first rehearsal completed, and a film is six sections (cold
#:             open, four acts, outro): 13 x 6 = 78, so about 80 of the 120.
#:             Cap 120 stands with that headroom recorded rather than
#:             trimmed, because the measurement is from two sections and not
#:             six.
#:   proposal  25 is the one number still untested: the stage has never run
#:             on its own. It is the bundled run's proposal span converted at
#:             the observed ratio, and it is the cap most likely to be wrong.
#:
#: If a cap is hit the stage FAILS and is not resumed, which is the point: a
#: cap raised to make a run pass measures nothing.
#:
#: ── RE-MEASURED FROM RUN #5, 2026-11-14 ─────────────────────────────────
#: The caps above were derived from the 2026-11-11 rehearsal, which never
#: reached scene_plan, assets or edit — so those three were converted
#: guesses. Run #5 ran all three on a real 158-scene, 1,191.9-second film
#: and two of them failed. These are the measurements:
#:
#:   scene_plan  41 SDK TURNS, AND THAT IS A COMPLETION MEASUREMENT. It
#:               wrote a schema-valid 158-scene plan at 20:56 and hit the
#:               40-turn cap at 20:57 — one turn past the cap, with the work
#:               done. So the need is KNOWN: 41.
#:                 41 + a third = 54.67 -> 55.
#:
#:   edit        61 SDK TURNS AND IT WAS NOT ENOUGH, so 61 is a FLOOR and
#:               not a need. Two attempts: at a cap of 30 it spent the lot
#:               on orientation (2m26s, ~6.4K output tokens net of thinking,
#:               no artifact); at 60 it did the orientation again plus the
#:               full word-level alignment (2,516 words, 0 unplaced) and
#:               still never reached edit_decisions.json.
#:                 61 + a third = 81.3 -> 81.
#:               THIS NUMBER IS WEAKER THAN scene_plan's AND SHOULD BE SAID
#:               SO: nobody has measured a finished edit stage. What makes
#:               81 plausible rather than arbitrary is that three of the
#:               costs inside the 61 were removed the same day —
#:               scripts/edit_decisions_digest.py hands over the artifact
#:               shape the stage was refused when it tried to read king-tut's
#:               (one denial, then inference); align_narration.py now skips
#:               an alignment whose inputs are unchanged, which is most of
#:               what attempt two spent its budget on; and the two
#:               inspection forms are allow-listed, which was 4 of the 61
#:               turns. If edit hits 81 the answer is NOT 108: it is that
#:               the stage is doing something nobody has accounted for, and
#:               $base.log will say what.
#:
#:   assets      NOT RE-MEASURED AND LEFT AT 30. It never hit its turn cap —
#:               it hit the 60-minute WALL cap, with its checkpoint already
#:               written. Turns were not its constraint, so a turn cap
#:               derived from it would be a number about nothing.
#:
#: "Plus a third" is the owner's margin, chosen 2026-11-14, on the same
#: reasoning as research's 40: a stage whose cost depends on the film has to
#: have somewhere to go on a harder one. It is a MARGIN, not a derivation.
#: WHAT THE STAGES ACTUALLY DID, runs #5 and #6, measured 2026-11-24 from
#: every `<stage>_stage.json` of 2026-11-11, -13, -14, -20 and -21. The
#: figure is `num_turns`, which is what `--max-turns` counts; a resumed
#: attempt ran with the doubled cap the run log tells the owner to pass.
#:
#:   stage       cap   runs #5 and #6                        verdict
#:   research     40   29 ok · 41 CAPPED · 68 ok (cap 80)    1 finish past
#:   proposal     25   26 CAPPED · 26 CAPPED · 30 ok (50)    1 finish past
#:   script      120   15 ok · 18 ok · 53 ok                 room to spare
#:   scene_plan   55   38 ok · 41 CAPPED(40) · 32 ok · 56 CAPPED   none
#:   assets       30   NO RECORD AT ALL, three runs running
#:   edit         81   61 CAPPED(60) · 82 CAPPED · 82 CAPPED · 132 ok (162)
#:                                                           1 finish past
#:   notes        15   never invoked in either run
#:
#: NOTHING IS RAISED. The rule is: raise a cap where the stage FINISHED
#: past it TWICE, and no stage has done that yet. Three are one occurrence
#: away — research, proposal and edit each finished once only after being
#: resumed with a doubled cap — and that is worth knowing in advance rather
#: than discovering on a Friday. The number to raise edit to, when it
#: happens again, is what it USED (132) plus the margin, not the 162 it was
#: given.
#:
#: SCRIPT IS THE OPPOSITE WARNING. Its three successes report 15, 18 and 53
#: turns against a cap of 120, while `modelUsage` counts 209, 250 and 265
#: exchanges and the bills were $18.86, $20.00 and $26.60. The two numbers
#: measure different things (see scripts/stage_usage.py), so a cap that
#: looks generous against one is not evidence of anything about the other.
#:
#: THE ASSETS STAGE HAS NO FIGURES BECAUSE IT LEAVES NO RECORD:
#: `assets_stage.json` is 0 bytes on 2026-11-11, -13 and -20, and the
#: ledger rows read "1h00m wall, None turns, $0.00". It is not cheap; it is
#: unmeasured, because it is stopped by the 60-minute WALL cap and the CLI
#: never gets to write its result. Its cap of 30 remains a number about
#: nothing, and a stage that cannot be measured cannot be budgeted.
#
# 2 x THE LARGEST TURN COUNT MEASURED, and a run killed AT the turn cap
# counts as at-least-that-many — see config/stage_caps.json. Measured
# against what actually completed, the old caps were budgets: research
# finished on 44 turns against a cap of 40, proposal on 29 against 25,
# scene_plan on exactly 55 against 55, and the edit stage was KILLED at 82
# against 81 with a decision artifact that validated.
#
# THE UNIT MATTERS, AND THE RUN LOG PRINTS THE OTHER ONE. These are CLI
# turns — `num_turns` in the result record — not transcript turns, which run
# 1.6 to 2.0 times higher. The `usage:` line in this log prints the
# TRANSCRIPT figure first because that is the one that explains the bill:
# the 2026-12-17 rehearsal reads "edit, 36m58s wall, 339 turns" for a stage
# whose num_turns was 159 against a cap of 264. Reading that line as the cap
# unit would derive a cap of 678 from a stage that used 159, so the line now
# names both and config/stage_caps.json records only the CLI figure.
#
# AFTER THE 2026-12-17 REHEARSAL: research completed at 75, proposal at 49
# (the closest any stage came to its cap), script at 79, assets at 43 — the
# first assets turn figure that has ever existed — edit at 159 and notes at
# 11. scene_plan gives no figure: it was killed at its 35-minute wall cap
# and left a 0-byte record.
TURNS_RESEARCH="${TURNS_RESEARCH:-150}"
TURNS_PROPOSAL="${TURNS_PROPOSAL:-98}"
TURNS_SCRIPT="${TURNS_SCRIPT:-172}"
TURNS_SCENE_PLAN="${TURNS_SCENE_PLAN:-112}"
TURNS_ASSETS="${TURNS_ASSETS:-90}"
TURNS_EDIT="${TURNS_EDIT:-318}"
TURNS_NOTES="${TURNS_NOTES:-22}"

#: How long the non-agent waiter gives the picture before it reports that
#: the render is still going. It does NOT kill it: a render killed near the
#: end leaves no file and no error, which is how three Noah attempts and six
#: hours were lost.
RENDER_TIMEOUT_HOURS="${RENDER_TIMEOUT_HOURS:-8}"

#: How long the wall watchdog waits between TERM and KILL, in seconds. TERM
#: then ten seconds then KILL left three assets records at 0 bytes; thirty
#: seconds, and waiting for the PROCESS to exit rather than for the file to
#: appear, is what replaced it. Named rather than inlined so the control in
#: tests/automation/test_result_record_survives_a_kill.py can kill a stage
#: for real in seconds instead of in a minute and a half.
WALL_GRACE_SECONDS="${WALL_GRACE_SECONDS:-30}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --brief) BRIEF="$2"; shift 2 ;;
    --resume) RESUME="$2"; shift 2 ;;
    --new) NEW_FILM=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --preflight) PREFLIGHT=1; shift ;;
    --remind)    REMIND=1; shift ;;
    --gate-hours) GATE_HOURS="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

mkdir -p "$LOGDIR"
"$REPO/scripts/rotate_logs.sh" >/dev/null 2>&1 || true
exec > >(tee -a "$LOGDIR/run.log") 2>&1

say() { printf '\n== %s == %s\n' "$(date +%H:%M:%S)" "$*"; }

#: Set NOTIFY=0 to print the message instead of sending it. For trying a
#: branch of this script by hand: on 2026-12-17 running `--remind` to see
#: what it printed sent the owner "PLUG IN — the run starts in one hour" at
#: 09:08 on a Thursday, 33 hours early. A script whose branches cannot be
#: exercised without messaging somebody gets exercised in production.
#: Whether the notes stage changed the script. "applied", "refused", or
#: empty on the first time round when no notes have been asked for.
NOTES_OUTCOME=""

NOTIFY="${NOTIFY:-1}"

notify() {  # best effort; a notifier that raises must not stop a render
  if [[ "$NOTIFY" == "0" ]]; then
    printf 'NOTIFY(suppressed): %s\n' "$1"
    return 0
  fi
  "$PY" "$REPO/lib/telegram.py" --send "$1" >/dev/null 2>&1 || true
}

# ── what a failed stage actually left behind ─────────────────────────────
#
# NAMES THE FILE THAT EXISTS. The three stage failure messages tailed
# `<stage>_stage.log`, which `scripts/stage_usage.py` wrote only when the
# agent left a closing report — and a stage that dies at its turn cap
# leaves `result: null`. On 2026-11-20 the edit stage stopped at
# error_max_turns after 141 turns and $7.74 with `edit_stage.log` absent
# and `edit_stage.err` 0 bytes, so the failure message was EMPTY. The
# report is always written now; this picks whichever file has something in
# it and says which one it read.
stage_evidence() {
  local base="$1" f
  for f in "$base.log" "$base.err" "$base.json"; do
    if [[ -s "$f" ]]; then
      echo "from $(basename "$f"):"
      tail -40 "$f"
      return 0
    fi
  done
  echo "$base.{log,err,json} are all missing or empty — the stage left no
evidence at all, which is itself the finding."
}

fail() {
  say "FAILED at $1"
  notify "<b>Weekly run failed</b>
stage: $1
$2

log: $LOGDIR/run.log"
  exit 1
}

# ── did a stage edit the code the film is traced to? ─────────────────────
#
# CHECKED AT THE END OF EVERY STAGE, not only at the start of the run.
#
# The start-of-run guard proves the film can be traced to a commit. It cannot
# notice a stage dirtying the tree WHILE the run is going, and on 2026-11-06
# both `claude -p` stages did exactly that: seven files under schemas/, lib/,
# scripts/ and remotion-composer/src/, between 20:00 and 22:48. Nothing said
# so until the NEXT run refused to start at 10:10 the following morning with
# "REFUSED: 7 uncommitted change(s) to code" — twelve hours later, by which
# time the only signal was a refusal with no author and no reason.
#
# `.claude/settings.json` denies Edit and Write under those directories in
# this worktree, which is the first line of defence and not the guarantee: a
# stage must be able to run arbitrary commands to make a film, so `sed -i`,
# `cat >` and a python script all remain. THIS is the guarantee, because it
# asks git rather than trusting a tool boundary.
#
# It does NOT revert anything. All seven of those edits were real fixes with
# real causes and were committed as 86e057c; a guard that had discarded them
# would have destroyed good work and hidden three live defects.
code_dirty() {
  git -C "$REPO" status --porcelain -- "${RUN_CODE[@]}" 2>/dev/null
}

assert_code_clean() {
  local stage="$1" dirty
  dirty="$(code_dirty)"
  [[ -z "$dirty" ]] && return 0
  say "$stage: THIS STAGE EDITED THE CODE TREE"
  printf '%s\n' "$dirty" | sed 's/^/         /'
  fail "$stage (edited the code)" "The $stage stage modified code the film is
traced to:

$dirty

Nothing has been reverted. Read the diff: the last stage to do this made
seven edits and all seven were real defects worth committing. Commit or
revert them, then re-fire — the run picks this film back up where it stopped.

docs/STAGE_CONTRACT.md tells a stage to report a defect in shared code rather
than fix it, and .claude/settings.json denies Edit and Write there."
}


# ── power ────────────────────────────────────────────────────────────────
#
# A RUN TAKES HOURS AND A CLAMSHELL MAC ON BATTERY SLEEPS THROUGH THEM.
# Measured on the 2026-10-30 run: on battery with the lid shut, the machine
# slept 75 times across two model stages and 19.5 hours of the 41 were sleep,
# each wake returning "Connection lost while your computer was asleep" — 36
# in the script stage (9.10 h) and 39 in the render stage (10.43 h). Then the
# battery ran down. `caffeinate -dimsu` runs throughout and cannot help: it
# does not hold a clamshell awake on battery.
#
# So battery at the start is a REFUSAL, not a warning. "Late beats none" does
# not apply, because late is not what happens — the film never arrives.
# Mid-run it is a PAUSE instead: by then there is a script, a scene plan and
# an asset bank on disk, and those are worth waiting for power to finish.
power_source() { pmset -g batt 2>/dev/null | sed -n "1s/.*drawing from '\([^']*\)'.*/\1/p"; }
power_charge() { pmset -g batt 2>/dev/null | sed -n '2s/.*	\([0-9]*%\);.*/\1/p'; }
on_battery()   { [[ "$(power_source)" == *Battery* ]]; }

POWER_WAIT_HOURS="${POWER_WAIT_HOURS:-6}"
POWER_POLL="${POWER_POLL:-120}"

# Pause here until the mains come back. $1 names where we are, so the
# notification says what is waiting rather than just that something is.
require_power() {
  local where="$1" waited=0 told=0 limit=$((POWER_WAIT_HOURS * 3600))
  # A dry run or a smoke run is minutes, not hours. Power is not its problem.
  [[ "${DRY_RUN:-0}" == "1" || "${SMOKE:-0}" == "1" ]] && return 0
  while on_battery; do
    if (( told == 0 )); then
      say "PAUSED before $where: on battery ($(power_charge))"
      notify "<b>Weekly run paused: on battery</b>
before: $where
charge: $(power_charge)

The work so far is on disk and will be picked up where it stopped. Plug in
and open the lid; the run carries on by itself within $((POWER_POLL / 60)) minutes.
It gives up after ${POWER_WAIT_HOURS}h on battery."
      told=1
    fi
    if (( waited >= limit )); then
      fail "$where" "on battery for ${POWER_WAIT_HOURS}h with no mains — stopped before $where"
    fi
    sleep "$POWER_POLL"
    waited=$((waited + POWER_POLL))
  done
  if (( told )); then
    say "power back ($(power_source)) — carrying on with $where"
    notify "<b>Weekly run resumed</b>
power: $(power_source) $(power_charge)
carrying on with: $where"
  fi
}


# ── which code is about to run ───────────────────────────────────────────
#
# THE RUNNER EXECUTES THE WORKING TREE, NOT A BRANCH. On 2026-10-30 that
# produced a full film from the unmerged `asset-library` branch, because a
# development checkout had been left there after a push to `automation`.
# Pushing a branch does nothing if the runner reads a different one.
#
# Two defences, and the first is the real one:
#
#   1. The plist points at a DEDICATED WORKTREE pinned to RUN_BRANCH
#      (~/Developer/wak3up-docs/runner), which no development checkout can
#      reach.
#   2. This check, which refuses to start if the tree it is in is not on
#      RUN_BRANCH or is not clean. A guard is worth having even behind a
#      worktree, because worktrees can be switched too.
#
# The branch and commit go in the log header and the start notice, so a run
# can always be traced to the code that made it.
RUN_BRANCH="${RUN_BRANCH:-automation}"
RUN_HEAD="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)"
RUN_ON="$(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"

# The dirty check is about CODE, not about what the runner itself writes.
# pick_topic.py writes artifacts/topic_briefs.json and reports/briefs/*.md
# into this very tree, so a tree that has ever run is dirty for ever — and a
# guard that refuses on that refuses every run after the first. Measured: the
# runner worktree was created clean at 09:25:52 on 2026-10-31 and was dirty
# with four generated files by 09:37:03. The guard exists so the film can be
# traced to the code that made it, so it is the code that must be committed.
RUN_CODE=(lib scripts schemas styles remotion-composer/src config.yaml)
RUN_DIRTY="$(git -C "$REPO" status --porcelain -- "${RUN_CODE[@]}" 2>/dev/null | wc -l | tr -d ' ')"
RUN_DIRTY_ALL="$(git -C "$REPO" status --porcelain 2>/dev/null | wc -l | tr -d ' ')"

# A render is hours long and a sleeping Mac is a stopped render. Measured on
# the 2026-10-30 run: the machine was on battery with the lid shut, slept 75
# times across two stages, and 19.5 hours of a 41-hour run were sleep — each
# wake costing an API round trip that came back "Connection lost while your
# computer was asleep". caffeinate cannot hold a clamshell awake on battery.
RUN_POWER="$(pmset -g batt 2>/dev/null | sed -n "1s/.*drawing from '\([^']*\)'.*/\1/p")"
RUN_CHARGE="$(pmset -g batt 2>/dev/null | sed -n '2s/.*	\([0-9]*%\);.*/\1/p')"

say "code: $RUN_ON @ $RUN_HEAD  (expected $RUN_BRANCH, $RUN_DIRTY uncommitted in code, $RUN_DIRTY_ALL in all)"
say "power: ${RUN_POWER:-unknown} ${RUN_CHARGE:-}"

COMPOSER_MODULES="$REPO/remotion-composer/node_modules"

# ── preflight: what Friday needs, asked on Thursday ──────────────────────
#
# EVERY CHECK RUNS. A preflight that stops at the first problem makes you fix
# one thing a day, and the whole point is to spend Thursday evening fixing
# everything at once rather than losing Friday to the second one.
#
# It picks no topic, opens no model, takes no lock and renders nothing, so it
# is free to run and cannot collide with a real run.
#
# A check earns its place by naming something that HAS failed, or that would
# fail silently hours in. docs/PREFLIGHT.md carries the reason for each.
PF_FAIL=0
PF_LINES=()

#: Set when the Mac could sleep through Friday — on battery, or AC sleep is
#: not 0. These two are shouted about rather than left in the table: every
#: other failure costs a stage, and this one costs the night. 19.5 hours of
#: run #2 went to a Mac asleep on battery, and `caffeinate` cannot hold a
#: clamshell awake.
PF_SLEEP_RISK=0

#: THE ONE ACTION per failure, in the order the checks ran. A preflight that
#: says what is wrong and not what to do is a notification you have to think
#: about at 21:00 on a Thursday, and three of them — 2026-11-26, -12-03 and
#: -12-10 — were read, understood and not acted on. Two of those cost the
#: whole Friday. Every FAIL now carries the single thing to do about it, and
#: the actions lead the message rather than trailing the table.
PF_ACTIONS=()

pf_ok()   { PF_LINES+=("PASS  $1 — $2"); printf '  PASS  %s — %s\n' "$1" "$2"; }
pf_skip() { PF_LINES+=("SKIP  $1 — $2"); printf '  SKIP  %s — %s\n' "$1" "$2"; }
pf_bad()  {
  local what="$1" why="$2" action="${3:-}"
  PF_LINES+=("FAIL  $what — $why")
  printf '  FAIL  %s — %s\n' "$what" "$why"
  if [[ -n "$action" ]]; then
    PF_ACTIONS+=("$action")
    printf '        DO: %s\n' "$action"
  else
    # A failure nobody wrote an action for is the defect this exists to
    # stop, so it is named as one rather than passing quietly.
    PF_ACTIONS+=("$what: no action was written for this failure — see docs/PREFLIGHT.md")
  fi
  PF_FAIL=$((PF_FAIL + 1))
}

preflight() {
  say "preflight: what Friday needs"

  # ── the tree the film is traced to ─────────────────────────────────────
  local branch
  branch="$(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "?")"
  if [[ "$branch" == "automation" ]]; then
    pf_ok "branch" "on automation"
  else
    pf_bad "branch" "on '$branch', not automation — the runner renders whatever is checked out here" \
      "cd $REPO && git checkout automation"
  fi

  local dirty
  dirty="$(code_dirty)"
  if [[ -z "$dirty" ]]; then
    pf_ok "code tree" "clean"
  else
    pf_bad "code tree" "$(printf '%s\n' "$dirty" | grep -c . ) uncommitted change(s) to code; assert_code_clean refuses mid-run" \
      "commit or revert them in $REPO — the runner is pull-only, so develop in fix-render-finalise and git merge --ff-only"
  fi

  # ── the renderer ───────────────────────────────────────────────────────
  if [[ -L "$COMPOSER_MODULES" ]]; then
    pf_bad "node_modules" "SYMLINK to $(readlink "$COMPOSER_MODULES") — the renderer would run another tree's install" \
      "rm $COMPOSER_MODULES && (cd $REPO/remotion-composer && npm ci)"
  elif [[ ! -d "$COMPOSER_MODULES" ]]; then
    pf_bad "node_modules" "missing" \
      "cd $REPO/remotion-composer && npm ci"
  elif [[ ! -x "$COMPOSER_MODULES/.bin/remotion" ]]; then
    pf_bad "node_modules" "present but no remotion binary — a partial install renders nothing" \
      "cd $REPO/remotion-composer && npm ci"
  else
    pf_ok "node_modules" "real directory, remotion present"
  fi

  # ── power ──────────────────────────────────────────────────────────────
  #
  # 19.5 hours of run #2 were lost to a Mac asleep on battery, and
  # `caffeinate` cannot hold a clamshell awake.
  local ps_out
  ps_out="$(pmset -g ps 2>/dev/null)"
  if [[ "$ps_out" == *"AC Power"* ]]; then
    pf_ok "power" "on mains"
  else
    pf_bad "power" "on BATTERY (${RUN_CHARGE:-?}) — the sleep policy below only applies on AC, so on battery this Mac sleeps after a minute" \
      "PLUG IN THE CHARGER AND OPEN THE LID. This one costs the whole night: the run REFUSES on battery, and it did on 2026-12-04 and 2026-12-11"
    PF_SLEEP_RISK=1
  fi

  local health
  health="$(pmset -g batt 2>/dev/null | grep -o "'[A-Za-z ]*'" | head -1 | tr -d "'")"
  if [[ -z "$health" || "$health" == "AC Power" || "$health" == "Battery Power" ]]; then
    pf_ok "battery" "reporting normally"
  else
    pf_ok "battery" "$health"
  fi

  # ── will the Mac be AWAKE when launchd fires? ──────────────────────────
  #
  # MEASURED 2026-11-10, and this is the check the others assume.
  # StartCalendarInterval fires 3-5 seconds after its minute while the Mac is
  # awake, honouring WorkingDirectory and EnvironmentVariables — and it does
  # NOT wake a sleeping Mac. An agent that is not there at its time does not
  # catch up when it comes back.
  # THE POLICY, decided 2026-11-10: the Mac never sleeps on AC. Not a wake
  # per agent — one setting covers every agent there will ever be, and a
  # machine that is simply awake cannot drop a firing.
  #
  # This asserts the setting rather than trusting that someone ran the
  # command: `sudo pmset -c sleep 0` does not survive every macOS update or
  # a new machine, and the failure it prevents is silent — launchd fires a
  # calendar job within five seconds when the Mac is awake and not at all
  # while it sleeps.
  #
  # Read from the AC POWER section specifically. The battery section on this
  # machine says `sleep 1`, so a parser that takes the first `sleep` line
  # reads the wrong policy and passes a Mac that sleeps after a minute.
  local ac_sleep
  ac_sleep="$(pmset -g custom 2>/dev/null | awk '
      /^AC Power:/ {ac = 1; next}
      /^[^ ]/      {ac = 0}
      ac && $1 == "sleep" {print $2; exit}')"
  if [[ "$ac_sleep" == "0" ]]; then
    pf_ok "sleep policy" "AC sleep 0 — the Mac stays awake on mains"
  else
    pf_bad "sleep policy" "AC sleep is '${ac_sleep:-unreadable}', not 0 — the Mac sleeps mid-run and launchd does not wake it" \
      "sudo pmset -c sleep 0 displaysleep 10"
    PF_SLEEP_RISK=1
  fi

  # ── the agents themselves ──────────────────────────────────────────────
  # EVERY AGENT ON DISK, not a list written here.
  #
  # It WAS a list written here, of four, and the preflight agent itself was
  # the fifth — so the check reported "all four loaded" on a machine with
  # five, and the one agent it could not vouch for was the one doing the
  # asking. tests/automation/test_runner_wiring.py already refuses a plist
  # that no schedule table covers, for the same reason; this is the runtime
  # half of it.
  local label loaded missing=0 agents plist
  agents="$(launchctl list 2>/dev/null)"
  for plist in "$REPO"/launchd/com.wak3up.docs.*.plist; do
    [[ -e "$plist" ]] || continue
    label="$(basename "$plist" .plist)"
    if [[ "$agents" == *"	$label"* ]]; then
      loaded=1
    else
      loaded=0
      missing=$((missing + 1))
      pf_bad "agent $label" "not loaded — it will never fire" \
        "launchctl bootstrap gui/$(id -u) $REPO/launchd/$label.plist"
    fi
  done
  [[ "$missing" == "0" ]] && pf_ok "agents" \
    "all $(ls "$REPO"/launchd/com.wak3up.docs.*.plist 2>/dev/null | wc -l | tr -d ' ') loaded"

  # ── disk ───────────────────────────────────────────────────────────────
  #
  # A film is about 12 GB of plate, look, type and delivery, and a full disk
  # fails at the mux with the render already paid for.
  local free_gb
  free_gb="$(df -g "$REPO" 2>/dev/null | awk 'NR==2 {print $4}')"
  if [[ -n "$free_gb" && "$free_gb" -ge 40 ]]; then
    pf_ok "disk" "${free_gb} GB free"
  else
    pf_bad "disk" "${free_gb:-?} GB free, under the 40 GB a film needs" \
      "$REPO/.venv/bin/python $REPO/scripts/retain_renders.py --apply"
  fi

  # WHERE THE SPACE IS, when there is not enough of it. A film leaves ~12 GB
  # of look.mp4 and type.mov behind, both rederivable from the plate, and
  # saying "32 GB free, under 40" without saying "and 10.75 GB of it is a
  # published film's cache" makes the reader go and find that out.
  #
  # Reported, never applied: deleting during a preflight is a side effect
  # nobody asked for, and the line carries the command.
  if [[ -x "$PY" ]]; then
    say "  $("$PY" "$REPO/scripts/retain_renders.py" --oneline 2>/dev/null \
             || echo "render retention: could not be surveyed")"
  fi

  # ── the interpreter every check below needs ────────────────────────────
  if [[ -x "$PY" ]]; then
    pf_ok "python" "$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)"
  else
    pf_bad "python" "no $PY — this tree has no .venv, and the checks below cannot run" \
      "cd $REPO && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
    pf_skip "telegram" "no interpreter"
    pf_skip "youtube" "no interpreter"
    pf_skip "pixazo" "no interpreter"
    local body_early verdict_early
    body_early="$(printf '%s\n' "${PF_LINES[@]}")"
    verdict_early="<b>Preflight: $PF_FAIL thing(s) to fix before Friday</b>"
    say "preflight: $PF_FAIL failure(s)"
    notify "$verdict_early

<pre>$body_early</pre>"
    return 1
  fi

  # ── Telegram: BOTH bots, because one working is not both ───────────────
  local tg
  tg="$("$PY" - <<'PY' 2>/dev/null
import json, os, urllib.request
from pathlib import Path
env = Path.home() / "Developer" / "wak3up-docs" / ".env"
vals = {}
if env.exists():
    for line in env.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            vals[k.strip()] = v.strip().strip('"').strip("'")
out = []
for name, key in (("notify", "TELEGRAM_DOCS_BOT_TOKEN"),
                  ("gate", "TELEGRAM_BOT_TOKEN")):
    token = os.environ.get(key) or vals.get(key, "")
    if not token:
        out.append(f"{name}:no token")
        continue
    try:
        with urllib.request.urlopen(
                f"https://api.telegram.org/bot{token}/getMe", timeout=15) as r:
            body = json.load(r)
        out.append(f"{name}:" + ("ok" if body.get("ok") else "refused"))
    except Exception as exc:                       # noqa: BLE001
        out.append(f"{name}:{type(exc).__name__}")
print(" ".join(out))
PY
)"
  if [[ "$tg" == *"notify:ok"* && "$tg" == *"gate:ok"* ]]; then
    pf_ok "telegram" "both bots answer"
  else
    pf_bad "telegram" "${tg:-no answer} — the gate bot and the notify bot are separate tokens" \
      "check TELEGRAM_BOT_TOKEN and TELEGRAM_DOCS_BOT_TOKEN in ~/Developer/wak3up-docs/.env; a RemoteDisconnected is usually transient, so re-run --preflight before changing anything"
  fi

  # ── YouTube ────────────────────────────────────────────────────────────
  if [[ -x "$PY" ]] && "$PY" "$REPO/scripts/check_youtube_auth.py" >/dev/null 2>&1; then
    pf_ok "youtube" "token valid and refreshing"
  else
    pf_bad "youtube" "scripts/check_youtube_auth.py says no — six months of disuse expires it" \
      "$REPO/.venv/bin/python $HOME/Developer/wak3up-docs/publish/yt_authorize.py (needs a browser)"
  fi

  # ── Pixazo, key and cap ────────────────────────────────────────────────
  local px
  px="$(REPO="$REPO" "$PY" - <<'PY' 2>/dev/null
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(os.environ["REPO"]) / "lib"))
import pixazo_quota as q
used = q.used_this_month()
cap = int(q.MONTHLY_FREE_IMAGES * q.CEILING)
ok, why = q.check(1)
print(f"{'ok' if ok else 'full'} {used}/{cap}")
PY
)"
  if [[ "$px" == ok* ]]; then
    pf_ok "pixazo" "${px#ok } images used this month"
  else
    pf_bad "pixazo" "${px:-unreadable} — a refusal mid-run wastes the stage that asked" \
      "nothing tonight if the monthly cap is simply spent — the illustration gate falls back to the bank; check the key in .env if it reads unreadable"
  fi

  # ── the 2.5D path, CONDITIONAL ON USE ──────────────────────────────────
  #
  # Asserted only when the pipeline can actually reach it. Nothing in the
  # weekly chain references the builder today, so a run that authors no 2.5D
  # cut must not be blocked by a dependency it never touches.
  if grep -qE 'build_25d_cuts|render_25d' "$REPO/scripts/run_weekly.sh" \
       "$REPO"/pipeline_defs/*.yaml 2>/dev/null; then
    local depth_py="$REPO/.venv-depth/bin/python" ver
    if [[ ! -x "$depth_py" ]]; then
      pf_bad "2.5D interpreter" "no $depth_py; DepthFlow needs typing.Self and the pipeline venv is 3.10" \
        "cd $REPO && python3.12 -m venv .venv-depth && .venv-depth/bin/pip install -r requirements-depth.txt"
    else
      ver="$("$depth_py" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)"
      if [[ "${ver%%.*}" -ge 3 && "${ver#*.}" -ge 11 ]]; then
        pf_ok "2.5D interpreter" "python $ver"
      else
        pf_bad "2.5D interpreter" "python $ver, under the 3.11 DepthFlow needs" \
          "rebuild .venv-depth with python3.12"
      fi
    fi
    if compgen -G "$HOME/.cache/huggingface/**/*Depth-Anything-V2-Small*" >/dev/null 2>&1; then
      pf_ok "depth weights" "in the HF cache"
    else
      pf_bad "depth weights" "not in ~/.cache/huggingface — a 95 MB download mid-run is a surprise" \
        "$REPO/.venv-depth/bin/python -c \"from transformers import pipeline; pipeline('depth-estimation', model='depth-anything/Depth-Anything-V2-Small-hf')\""
    fi
  else
    pf_skip "2.5D" "nothing in the weekly chain reaches the builder, so its dependencies are not required tonight"
  fi

  # ── say so ─────────────────────────────────────────────────────────────
  local body verdict loud=""
  body="$(printf '%s\n' "${PF_LINES[@]}")"
  if [[ "$PF_FAIL" == "0" ]]; then
    verdict="<b>Preflight: ready for Friday</b>"
  else
    verdict="<b>Preflight: $PF_FAIL thing(s) to fix before Friday</b>"
  fi
  if [[ "$PF_SLEEP_RISK" == "1" ]]; then
    loud="
<b>⚠ THIS MAC CAN SLEEP THROUGH FRIDAY.</b>
launchd fires a calendar agent within five seconds while the Mac is awake,
and not at all while it sleeps. Plug in, and:
<code>sudo pmset -c sleep 0 displaysleep 10</code>
"
  fi
  local todo=""
  if (( ${#PF_ACTIONS[@]} > 0 )); then
    todo="
<b>Do this:</b>
$(printf '· %s\n' "${PF_ACTIONS[@]}")
"
  fi
  say "preflight: $PF_FAIL failure(s), sleep risk $PF_SLEEP_RISK"
  notify "$verdict
$loud$todo
<pre>$body</pre>

Fix tonight and re-run: <code>scripts/run_weekly.sh --preflight</code>"
  [[ "$PF_FAIL" == "0" ]] && return 0 || return 1
}


# ── the hour before: the one thing that can still be fixed ───────────────
#
# WHY A SECOND CHECK EXISTS, against the preflight plist's own old comment.
#
# That comment said "a check at 18:00 Friday would be a notification that
# Friday is already lost", and for an expired token or a missing node_modules
# it is right — those need a browser or an npm ci. But the thing that
# actually lost two Fridays is not in that category:
#
#   2026-12-04 19:07  REFUSED: on battery (59%) — plug in, open the lid
#   2026-12-11 19:09  REFUSED: on battery (10%) — plug in, open the lid
#
# Both had a Thursday preflight that said BATTERY, in writing, on Telegram,
# 22 hours earlier. The fix takes ten seconds and has to be done by a person
# standing next to the machine, which is exactly the kind of thing a
# reminder an hour before is for and a reminder a day before is not.
#
# So this checks only what can still be changed at 18:00 and says the one
# sentence. It opens no model, takes no lock, picks no topic.
remind() {
  local ps_out charge ac_sleep free_gb ready=1 lines=()

  ps_out="$(pmset -g ps 2>/dev/null)"
  charge="$(printf '%s' "$ps_out" | grep -oE '[0-9]+%' | head -1)"
  if [[ "$ps_out" == *"AC Power"* ]]; then
    lines+=("✓ on mains${charge:+ ($charge)}")
  else
    lines+=("✗ ON BATTERY${charge:+ ($charge)} — the run REFUSES on battery")
    ready=0
  fi

  ac_sleep="$(pmset -g custom 2>/dev/null | awk '
      /^AC Power:/ {ac = 1; next}
      /^[^ ]/      {ac = 0}
      ac && $1 == "sleep" {print $2; exit}')"
  if [[ "$ac_sleep" == "0" ]]; then
    lines+=("✓ the Mac stays awake on mains")
  else
    lines+=("✗ AC sleep is '${ac_sleep:-unreadable}', not 0 — sudo pmset -c sleep 0 displaysleep 10")
    ready=0
  fi

  free_gb="$(df -g "$REPO" 2>/dev/null | awk 'NR==2 {print $4}')"
  if [[ -n "$free_gb" && "$free_gb" -lt 40 ]]; then
    lines+=("✗ ${free_gb} GB free, under the 40 GB a film needs — scripts/retain_renders.py --apply")
    ready=0
  else
    lines+=("✓ ${free_gb:-?} GB free")
  fi

  say "reminder: $(if (( ready )); then echo ready; else echo NOT READY; fi)"
  printf '  %s\n' "${lines[@]}"

  if (( ready )); then
    notify "<b>Tonight's film starts in one hour.</b>
Nothing to do — the Mac is plugged in and awake.

<pre>$(printf '%s\n' "${lines[@]}")</pre>"
  else
    notify "<b>⚠ PLUG IN AND OPEN THE LID — the run starts in one hour.</b>
On battery the run refuses outright and there is no film this week. That is
what happened on 2026-12-04 and 2026-12-11.

<pre>$(printf '%s\n' "${lines[@]}")</pre>"
  fi
  return $(( ready ? 0 : 1 ))
}

# ── preflight exits here: no lock, no caffeinate, no topic, no model ─────
#
# BEFORE the fail-fast guards below, not after. They call `fail()`, which
# exits on the first problem — right for a run that must not start, wrong for
# a check whose whole job is to list everything that needs fixing tonight.
if [[ "$PREFLIGHT" == "1" ]]; then
  preflight
  exit $?
fi

# The hour-before reminder exits here for the same reasons: no lock, no
# caffeinate, no topic, no model. It must be able to run while a real run is
# somehow still going.
if [[ "$REMIND" == "1" ]]; then
  remind
  exit $?
fi

if [[ "$RUN_ON" != "$RUN_BRANCH" ]]; then
  notify "<b>Weekly run refused to start</b>
The checkout at $REPO is on <b>$RUN_ON</b>, not <b>$RUN_BRANCH</b>.

A run from the wrong branch makes a film out of code that has not been
merged, and the gates it passes are not the gates anyone agreed to. Put the
tree back on $RUN_BRANCH, or set RUN_BRANCH if this is deliberate."
  say "REFUSED: on $RUN_ON, expected $RUN_BRANCH"
  exit 7
fi

if [[ "$RUN_DIRTY" != "0" ]]; then
  notify "<b>Weekly run refused to start</b>
$REPO is on $RUN_BRANCH but has <b>$RUN_DIRTY uncommitted change(s) to code</b>
(${RUN_CODE[*]}).

The film would be made from code that is in no commit, so nothing could be
traced back to it afterwards. Commit or stash, then re-run."
  say "REFUSED: $RUN_DIRTY uncommitted change(s) to code on $RUN_BRANCH"
  exit 7
fi

if [[ "$RUN_POWER" == *Battery* ]]; then
  notify "<b>not running: on battery / lid closed</b>
plug in, open the lid, re-fire with
<code>launchctl kickstart -k gui/$(id -u)/com.wak3up.docs.weekly</code>

charge: ${RUN_CHARGE:-?}. A run takes hours; a clamshell Mac on battery
sleeps through them and the battery runs out before the film is made."
  say "REFUSED: on battery (${RUN_CHARGE:-?}) — plug in, open the lid, re-fire"
  exit 7
fi

# ── a claude -p stage, resumable ────────────────────────────────────
#
# Output is JSON so the turns and the cost can be recorded; the agent's own
# closing report is pulled back out into <stage>.log, because that report was
# the most useful artifact of the first attended run and switching formats
# must not cost it.
#
# $1 stage name   $2 log basename   $3 prompt   $4 turn cap (0 = uncapped)
# Did this stage finish, whatever the exit code says? The checkpoint is the
# authority: lib/checkpoint.py will not write a gated stage `completed`
# without its artifact passing that artifact's own schema, which is a
# stronger statement than "the process exited 0". Used by BOTH cap rules.
# The script gate said no, or nobody answered. RECORD IT.
#
# Until 2026-11-11 the three abort paths wrote NOTHING: `say "aborted by
# reply"` and exit 0. Verified by running the real gate block and replying
# "no" — no checkpoint, no note, nothing on disk. And a refused film is not
# merely stopped, it is ABANDONED SILENTLY: unfinished_film.py will not
# resume it because the script was never approved, and the topic picker
# excludes any subject that has a directory under projects/, so the subject
# never comes up again either. The only trace was a line in a log nobody
# reads and a Telegram message from the gate.
#
# A `failed` checkpoint carries the reason and does not require the
# artifact, so resume_state.py reports the stage as not done WITH the cause.
# This is deliberately not fatal: the run is already stopping in an orderly
# way, and failing to write a record is not a reason to crash instead.
record_gate_outcome() {
  local why="$1"
  "$PY" "$REPO/scripts/write_checkpoint.py" --project "$SLUG" \
    --stage script --status failed --error "$why" >/dev/null \
    || say "WARNING: could not record the gate outcome ($why)"
  notify "<b>script gate: the film stopped here</b>
project: <code>$SLUG</code>
reason: $why

Recorded in <code>checkpoint_script.json</code> as failed, with that reason,
so the next run can see why rather than finding a project directory and no
explanation.

NOTHING RESUMES THIS BY ITSELF. The script was never approved, so
unfinished_film.py leaves it alone, and the topic picker skips the subject
while projects/$SLUG exists. To start it again, delete that directory; to
try the same script again, re-fire with
<code>scripts/run_weekly.sh --resume $SLUG</code>."
}

stage_finished_anyway() {
  "$PY" "$REPO/scripts/resume_state.py" --project "$SLUG" \
    --is-done "$1" >/dev/null 2>&1
}

# THE ARTIFACT IS THE WORK; THE CHECKPOINT IS BOOKKEEPING.
#
# `stage_finished_anyway` asks whether the stage SAID it finished. Run #5
# showed that question being wrong in both directions on one night:
#
#   scene_plan wrote a valid 158-scene plan at 20:56 and hit its cap at
#   20:57, one turn before it could checkpoint — so it had said nothing, and
#   $5.83 of correct work was failed over bookkeeping;
#
#   assets checkpointed `completed` at 21:33 and kept writing until 22:08,
#   so what it had SAID was 33 minutes stale when the rule believed it.
#
# So the runner now asks the artifact. scripts/reconcile_checkpoint.py
# validates the canonical artifact against its schema and makes the
# checkpoint match it — writing one that was never written, replacing one
# written mid-stage — or exits non-zero when the artifact is missing or
# invalid, which is still a failed stage. It refuses the `script` stage by
# name: that checkpoint carries the owner's reply at the gate.
# THE MODEL'S JOB ENDS AT THE DECISION.
#
# The edit stage owes five outputs. One of them — edit_decisions.json — is a
# judgement: which cut lands where, how long it holds, which bed plays under
# which act. The other four are ARITHMETIC performed on that judgement:
# lib/build_render_props.py turns the EDL into the props Remotion reads and
# drives lib/mix_audio.py from the EDL's own `music` block, which the
# artifact itself calls "the source of truth ... renders/mix_report.json is
# the measured RESULT of this block, not a second opinion".
#
# So a model that has made the decision has finished the part only a model
# can do, and on 2026-12-16 the edit stage spent its whole 81-turn cap, wrote
# a valid 151-cut EDL on the measured clock (1279.3s against the narration's
# 1279.23s), and was failed for not having run two deterministic scripts.
# $9.27 for a decision that was right, refused over bookkeeping a shell can
# do in ninety seconds.
#
# The runner therefore finishes them HERE, before it judges the hand-off, and
# only when the EDL validates against its own schema — an invalid EDL is a
# stage that genuinely did not finish, and nothing is built from it.
complete_stage_outputs() {
  local stage="$1" ed valid
  [[ "$stage" == "edit" ]] || return 0
  ed="$REPO/projects/$SLUG/artifacts/edit_decisions.json"
  [[ -f "$ed" ]] || return 0

  valid="$("$PY" -c '
import json, sys
sys.path.insert(0, sys.argv[1])
from schemas import artifacts as A
try:
    A.validate_artifact("edit_decisions", json.load(open(sys.argv[2])))
    print("VALID")
except Exception as error:
    print(f"INVALID {type(error).__name__}: {str(error)[:200]}")
' "$REPO" "$ed" 2>&1)" || valid="INVALID (the validator itself failed)"
  if [[ "$valid" != VALID* ]]; then
    say "edit: edit_decisions.json does NOT validate — building nothing from it"
    say "      $valid"
    return 0
  fi

  say "edit: the EDL validates — the runner builds the props and the mix itself"
  "$PY" "$REPO/lib/build_render_props.py" --project "$SLUG" \
      "$REPO/projects/$SLUG/assets/music/candidates" --reuse-audio \
      2>&1 | sed 's/^/         /' || \
    say "      build_render_props exited non-zero — the reconciler below is \
what decides whether what it did leave is enough"
  return 0
}

# ── a stage that finished must leave a checkpoint, agent or no agent ─────
#
# Found 2026-12-17 verifying bakumatsu's publish: SEVEN published films and
# not one `checkpoint_compose.json` or `checkpoint_publish.json` between
# them. Not a fault of any film — `compose` and `publish` are the two
# MODEL-FREE stages, run from here as plain commands, and no plain command
# in this chain called write_checkpoint.py. So every film ended its life
# reading "an artifact exists but no completed checkpoint", which is also
# what a half-finished stage leaves: the two were indistinguishable.
#
# NOT FATAL. By the time either of these runs the film is rendered or
# already on the channel, and failing the week over bookkeeping would be the
# worse error. It is said loudly instead, which is the thing that was
# missing — nothing ever said the checkpoints were absent.
checkpoint_stage() {
  local stage="$1"; shift
  local args=(--project "$SLUG" --stage "$stage" --human-approved) a
  for a in "$@"; do args+=(--artifact "$a"); done
  if "$PY" "$REPO/scripts/write_checkpoint.py" "${args[@]}" \
       > "$LOGDIR/checkpoint_$stage.log" 2>&1; then
    say "$stage: checkpoint written"
  else
    say "$stage: NO CHECKPOINT — $(tail -2 "$LOGDIR/checkpoint_$stage.log")"
  fi
}

reconcile_stage() {
  local stage="$1" out
  # Deterministic outputs first, THEN the judgement. See
  # complete_stage_outputs: the model's job ends at the decision.
  complete_stage_outputs "$stage"
  out="$("$PY" "$REPO/scripts/reconcile_checkpoint.py" \
          --project "$SLUG" --stage "$stage" 2>&1)" || {
    printf '%s\n' "$out"
    return 1
  }
  printf '%s\n' "$out"
  return 0
}

# ── a deterministic step, with a result record of its own ────────────────
#
# THE MODEL STAGE ENDS AT ITS DECISION. Everything downstream of a decision
# that a shell can compute belongs here, not inside a `claude -p` stage, and
# the audit of 2026-12-17 counted what the alternative costs: the 2026-12-16
# edit stage spent its whole 81-turn cap producing a valid 151-cut EDL and
# was then FAILED because three arithmetic outputs were missing — props, mix
# and mix report, ninety seconds of shell. The 2026-12-16 assets stage was
# failed twice for a bed fetch and a bank build.
#
# Each step leaves `<name>_step.json` beside the stage records, so a step
# that quietly did nothing is as visible as a stage that did: rc, seconds,
# and the one line it reported. `fatal` says whether the film stops.
runner_step() {
  local name="$1" fatal="$2"; shift 2
  local t0 t1 rc log record
  log="$LOGDIR/$name.log"
  record="$LOGDIR/${name}_step.json"
  t0=$(date +%s)
  "$@" > "$log" 2>&1
  rc=$?
  t1=$(date +%s)
  "$PY" - "$record" "$name" "$rc" "$((t1 - t0))" "$log" <<'STEPEOF'
import json, sys
from pathlib import Path
record, name, rc, secs, log = sys.argv[1:6]
text = Path(log).read_text(errors="replace") if Path(log).exists() else ""
tail = [l for l in text.splitlines() if l.strip()][-3:]
Path(record).write_text(json.dumps({
    "step": name,
    "exit_code": int(rc),
    "seconds": int(secs),
    "log": log,
    "last_lines": tail,
}, indent=1) + "\n")
STEPEOF
  if (( rc == 0 )); then
    say "$name: ok ($((t1 - t0))s)"
    return 0
  fi
  if [[ "$fatal" == "fatal" ]]; then
    fail "$name" "$(tail -10 "$log")"
  fi
  say "$name: exited $rc in $((t1 - t0))s — NOT fatal, carrying on"
  say "$(tail -3 "$log")"
  return "$rc"
}

# ── A PID IS NOT AN IDENTITY ─────────────────────────────────────────────
#
# TWO STAGES HAVE BEEN KILLED BY A WATCHDOG THAT WAS NOT THEIRS:
#
#   2026-11-14 10:49  edit        died at 39 seconds, no record, no error
#   2026-12-16 15:43  scene_plan  died at 22 seconds, 0-byte record
#
# Both look like nothing at all in the log: `usage: edit, 39s wall` and then
# FAILED. The mechanism was found on 2026-12-16 — three orphaned wall-cap
# watchdogs were still running on this machine (84133, 94311, 95163), left
# behind when earlier runs were killed mid-stage. Each was sleeping out its
# budget holding a `$cpid` from a run that no longer existed, and macOS
# recycles pids. When one woke up it sent TERM to whatever now held that
# number, which both times was the next run's `claude -p`.
#
# So a watchdog asks two questions before it signals anything:
#
#   1. is the run that started me still alive? An orphan answers no and
#      exits without signalling, which closes the whole class.
#   2. is this pid still the process I was started for? `lstart` is the
#      process's start time and it does not survive recycling, so a pid
#      that has been reused has a different one.
#
# Either answer alone would have prevented both deaths. Both are cheap.
process_start() { ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ *//'; }

same_process() {  # pid, the start time it had when we started watching it
  local pid="$1" want="$2" now
  now="$(process_start "$pid")"
  [[ -n "$now" && "$now" == "$want" ]]
}

claude_stage() {
  local name="$1" base="$2" prompt="$3" cap="${4:-0}"
  local attempt=1 resumes=0 rc t0 t1 classified kind secs resets back
  local wall_var wall_min wall_s cpid wpid marker sid cstart
  local -a args

  # THE WALL CAP. macOS ships no timeout(1) and no gtimeout, so the watchdog
  # is built here: run claude in the background, and a second background
  # process that sleeps the budget and then signals it. The marker file is
  # how the two are told apart afterwards — a TERM'd claude and a claude that
  # failed on its own both come back non-zero.
  wall_var="WALL_$(printf '%s' "$name" | tr '[:lower:]-' '[:upper:]_')"
  wall_min="${!wall_var:-0}"
  wall_s=$(( wall_min * 60 ))

  while true; do
    # ── NAME THE SESSION BEFORE IT STARTS ────────────────────────────────
    #
    # Six 0-byte result records — assets on 2026-11-11, -13 and -20, script
    # on 2026-11-27, scene_plan and assets on 2026-12-16 — and in every one
    # of them the session id was only ever IN the record that was never
    # written, so the transcript holding the figures could not be found
    # afterwards either. Generated here, passed to the CLI, and handed to
    # stage_usage.py whether the stage finishes or not.
    sid="$(uuidgen | tr 'A-Z' 'a-z')"
    args=(-p "$prompt" --permission-mode acceptEdits --output-format json
          --session-id "$sid")
    (( cap > 0 )) && args+=(--max-turns "$cap")
    marker="$base.timedout"
    rm -f "$marker"
    t0=$(date +%s)
    # ONE INVOCATION OF claude, ALWAYS. tests/automation/test_runner_wiring.py
    # requires exactly one, and it is right to: two call sites are two sets
    # of flags that drift. So the stage is always backgrounded and waited
    # on, and the watchdog is the only thing conditional on a wall cap.
    claude "${args[@]}" > "$base.json" 2> "$base.err" &
    cpid=$!
    cstart="$(process_start "$cpid")"
    wpid=""
    if (( wall_s > 0 )); then
      (
        sleep "$wall_s"
        # NOT `kill -0`, which only asks whether SOMETHING holds this pid.
        # See "A PID IS NOT AN IDENTITY" above: two stages have been killed
        # by an orphaned watchdog signalling a recycled pid.
        if ! kill -0 "$RUNPID" 2>/dev/null; then
          exit 0            # orphan: the run that started me is gone
        fi
        if same_process "$cpid" "$cstart"; then
          : > "$marker"
          kill -TERM "$cpid" 2>/dev/null
          # LET IT WRITE ITS RESULT. TERM then ten seconds then KILL left
          # `assets_stage.json` at 0 bytes on 2026-11-11, -13 and -20 — three
          # runs in which the assets stage was killed before the CLI could
          # flush its result record, so its turn cap, its cost and its turn
          # count measured nothing at all. Thirty seconds, and the condition
          # is the PROCESS EXITING rather than the file appearing: a file
          # that is non-empty may still be half-written, and the only moment
          # the record is certainly complete is after the writer is gone.
          for _ in $(seq 1 "$WALL_GRACE_SECONDS"); do
            same_process "$cpid" "$cstart" || break
            sleep 1
          done
          # Asked again: the thirty seconds are long enough for the stage to
          # exit and the pid to be handed to something else.
          if same_process "$cpid" "$cstart"; then
            kill -KILL "$cpid" 2>/dev/null
          fi
        fi
      ) &
      wpid=$!
    fi
    # THE WATCHDOG DIES WITH THE RUN, not only with a clean stage. The three
    # orphans found on 2026-12-16 were left by runs killed between these two
    # lines; the kill below only ever ran on the happy path.
    trap 'kill "$wpid" 2>/dev/null' EXIT INT TERM
    wait "$cpid"
    rc=$?
    if [[ -n "$wpid" ]]; then
      kill "$wpid" 2>/dev/null
      wait "$wpid" 2>/dev/null
    fi
    # Back to the run's own cleanup, so the lock is still removed on exit.
    trap cleanup EXIT
    trap - INT TERM
    t1=$(date +%s)

    # `--wall-min` so an empty result record can be reported as what it is
    # rather than as a stage with no figures. The marker file is still on
    # disk at this point; the WALL_CLOCK DECISION below removes it.
    "$PY" "$REPO/scripts/stage_usage.py" "$base.json" \
      --stage "$name" --seconds $((t1 - t0)) --attempt "$attempt" \
      --wall-min "$wall_min" --session-id "$sid" \
      --ledger "$LOGDIR/usage.jsonl" --report "$base.log" || true

    # WHAT KIND OF STOP WAS IT. Asked before the exit code is trusted,
    # because a stage that spends its turn cap may still exit 0, and a stage
    # treated as finished when it ran out of turns hands a half-written
    # artifact to the next stage as if it were done.
    #
    # The classifier reads the result record's STRUCTURED fields first. On
    # 2026-11-06 this was a prose match only, and the limit said "You've hit
    # your 5-hour limit" — the window is named after its length now, and
    # every pattern assumed the word session, usage or rate against "limit".
    # The JSON said "api_error": "usage_limit_reached" in as many words. The
    # reset time parsed fine. The run failed instead of sleeping 2h47m and
    # going back in at 02:21, and that cost the film.
    # Before the exit code is read: a stage that dirtied the code stops the
    # run whether it thinks it succeeded or not. A usage limit is not a
    # reason to resume into a tree somebody now has to reconcile by hand.
    assert_code_clean "$name"

    classified="$("$PY" "$REPO/scripts/usage_limit.py" --classify \
                  "$base.json" "$base.err" 2>/dev/null || echo KIND=error)"
    kind="$(printf '%s' "$classified" | sed -n 's/^KIND=//p')"

    # A WEEKLY CAP IS NOT SLEPT ON. Owner's ruling, 2026-11-07: a Friday run
    # blocked until Monday cannot make Monday's film anyway, and six hourly
    # retries — which is what the old one-hour fallback produced for every
    # weekly-shaped message — is the worst of the three options. There is no
    # API key to fall back to on a subscription, so the honest move is to
    # say when it comes back and stop.
    if [[ "$kind" == "weekly_limit" ]]; then
      resets="$(printf '%s' "$classified" | sed -n 's/^RESETS=//p')"
      say "$name: WEEKLY usage limit ($resets) — failing now, not sleeping"
      notify "<b>weekly usage limit — the run has stopped</b>
stage: $name
$resets

Not slept on: a weekly cap is days, not hours, and a run that waits that
long cannot make the week's film anyway. Nothing is lost — every finished
stage is checkpointed, so re-firing after the reset picks this film up where
it stopped:

<code>launchctl kickstart -k gui/$(id -u)/com.wak3up.docs.weekly</code>"
      return 10
    fi

    # ── WALL_CLOCK DECISION (sliced out and executed by
    # tests/automation/test_wall_clock_cap.py — keep the markers) ──
    if [[ -e "$marker" ]]; then
      rm -f "$marker"
      # THE SAME RULE AS THE TURN CAP: a stage that finished and then ran
      # over the clock is not a failed stage. The checkpoint is the
      # authority, and it says whether the artifact exists and passes its
      # own schema.
      if stage_finished_anyway "$name"; then
        say "$name: over its ${wall_min}-minute wall cap AFTER checkpointing completed — warning, not failing"
        notify "<b>stage ran over its clock, but had already finished</b>
stage: $name
wall cap: $wall_min minutes

It checkpointed <code>completed</code> before the clock ran out, so the work
is done and the next stage can read it. The run CARRIES ON.

Worth a look: a stage that needs its whole budget has no margin, and the
next film on a harder topic may not finish. $base.log has what it was doing."
        return 0
      fi
      # NO CHECKPOINT IS NOT THE SAME AS NO WORK. Ask the artifact.
      if reconcile_out="$(reconcile_stage "$name")"; then
        say "$name: over its ${wall_min}-minute wall cap with no checkpoint, but its ARTIFACT VALIDATES — the runner wrote the checkpoint — warning, not failing"
        say "$reconcile_out"
        notify "<b>stage ran over its clock; its artifact is good</b>
stage: $name
wall cap: $wall_min minutes

It never checkpointed, but its canonical artifact validates against its own
schema, so the runner wrote the checkpoint from the artifact's final
bytes. The run CARRIES ON.

<pre>$reconcile_out</pre>

Worth a look: the stage ran out of clock, so its budget is too tight even
though the work came out right. $base.log has what it was doing."
        return 0
      fi
      say "$name: NO completed checkpoint after ${wall_min} minutes, and its artifact does not validate — FAILING"
      say "$reconcile_out"
      notify "<b>stage ran out of time</b>
stage: $name
wall cap: $wall_min minutes
checkpoint: <b>not completed</b>

The wall clock is the real budget, because cost tracks TIME and not SDK
turns — measured 2026-11-11, the script stage spent \$18.86 over 32 minutes
inside 15 of its 120 turns. A stage that has not finished in its budget is
not about to.

The artifact was checked too, and it is missing or does not validate:
<pre>$reconcile_out</pre>

Nothing is lost that was checkpointed. Read $base.log for what it was doing,
then either fix the cause or raise this stage's budget deliberately:

<code>$wall_var=$(( wall_min * 2 )) scripts/run_weekly.sh --resume $SLUG</code>"
      return 11
    fi
    # ── END WALL_CLOCK DECISION ──

    # ── MAX_TURNS DECISION (sliced out and executed by
    # tests/automation/test_cap_hit_after_finishing.py — keep the markers) ──
    if [[ "$kind" == "max_turns" ]]; then
      # A STAGE THAT FINISHED AND THEN OVERRAN IS NOT A FAILED STAGE.
      #
      # The 2026-11-11 proposal stage wrote five concepts, selected one,
      # and checkpointed `completed` — the checkpoint writer validates the
      # artifact against its schema, so that file is proof the packet is
      # good — and THEN spent its last turn and was failed for it. The run
      # stopped with every artifact on disk and resume_state reading
      # research [x] proposal [x].
      #
      # On a Friday that is a film abandoned over bookkeeping. The contract
      # asks a stage to "stop and write what you have" when it is running
      # out; this one did better than that and was punished for it.
      #
      # The checkpoint is the authority, not the exit code: a `completed`
      # checkpoint cannot be written without the artifact passing its own
      # schema, which is a stronger statement than "the process exited 0".
      if stage_finished_anyway "$name"; then
        say "$name: hit the ${cap}-turn cap AFTER checkpointing completed — warning, not failing"
        notify "<b>stage overran its cap, but had already finished</b>
stage: $name
cap: $cap turns

It checkpointed <code>completed</code> before running out, and a completed
checkpoint is only written when the artifact passes its own schema — so the
work is done and the next stage can read it. The run CARRIES ON.

Worth a look anyway: a stage that finishes on its last turn has no margin,
and the next film on a harder topic may not finish at all. $base.log has
what it was doing."
        return 0
      fi
      # THE GENERAL CASE THE RULE ABOVE MISSED. scene_plan, run #5: a valid
      # artifact and no checkpoint, because the cap landed in the one turn
      # between finishing the work and recording it.
      if reconcile_out="$(reconcile_stage "$name")"; then
        say "$name: hit the ${cap}-turn cap with no checkpoint, but its ARTIFACT VALIDATES — the runner wrote the checkpoint — warning, not failing"
        say "$reconcile_out"
        notify "<b>stage overran its cap; its artifact is good</b>
stage: $name
cap: $cap turns

It ran out of turns before it could checkpoint, but its canonical artifact
validates against its own schema, so the runner wrote the checkpoint from
the artifact's final bytes. The run CARRIES ON. This is run #5's
scene_plan, which was failed for exactly this and cost \$5.83 to redo.

<pre>$reconcile_out</pre>

Worth a look anyway: a stage that finishes on its last turn has no margin,
and the next film on a harder topic may not finish at all. $base.log has
what it was doing."
        return 0
      fi
      say "$name: hit the ${cap}-turn cap and its artifact is missing or invalid — FAILING, not resuming"
      say "$reconcile_out"
      notify "<b>stage hit its turn cap</b>
stage: $name
cap: $cap turns

No completed checkpoint, AND the artifact is missing or does not validate:

<pre>$reconcile_out</pre>

so the next stage would build on nothing. A stage given a budget will spend
it again, so this is not resumed. Either the stage is looping — read $base.log for what
it was doing — or the cap is too tight for this film. Raise it and re-fire:

<code>TURNS_$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')=$((cap * 2)) scripts/run_weekly.sh --resume $SLUG</code>"
      return 9
    fi
    # ── END MAX_TURNS DECISION ──

    [[ $rc -eq 0 ]] && return 0

    # A usage limit, or a real failure? Only the first is slept on.
    if [[ "$kind" == "usage_limit" ]]; then
      resumes=$((resumes + 1))
      if (( resumes > MAX_RESUMES )); then
        say "$name: usage limit again after $MAX_RESUMES resumes — giving up"
        return "$rc"
      fi
      secs="$(printf '%s' "$classified" | sed -n 's/^SECONDS=//p')"
      resets="$(printf '%s' "$classified" | sed -n 's/^RESETS=//p')"
      back="$(date -v +"${secs}"S +%H:%M 2>/dev/null || date -d "+${secs} seconds" +%H:%M)"
      say "$name: usage limit ($resets) — sleeping ${secs}s, back at $back (resume $resumes/$MAX_RESUMES)"
      notify "<b>paused: usage limit, resuming at $back</b>
stage: $name
$resets
resume $resumes of $MAX_RESUMES"
      sleep "$secs"
      attempt=$((attempt + 1))
      continue
    fi
    return "$rc"
  done
}

# Has this project already finished this stage? Used to skip a stage on a
# resume rather than paying a model to read resume_state.py and be told
# there was nothing to do.
stage_done() {
  "$PY" "$REPO/scripts/resume_state.py" --project "$SLUG" --is-done "$1" \
    >/dev/null 2>&1
}

# ── the renderer's own dependencies ──────────────────────────────────────
#
# `COMPOSER_MODULES` is set above, where the preflight can reach it, and
# re-derived here so THIS BLOCK STAYS SELF-CONTAINED:
# tests/automation/test_node_modules_is_real.py slices it out and executes it
# against a fake REPO, which is the only way a start check gets exercised
# without breaking a real tree.
COMPOSER_MODULES="${COMPOSER_MODULES:-$REPO/remotion-composer/node_modules}"
#
# WHY THIS IS A START CHECK AND NOT A COMMENT.
#
# `runner/remotion-composer/node_modules` was a SYMLINK into the dev
# checkout at OpenMontage/remotion-composer/node_modules — 733 MB shared
# between two worktrees on two different branches. Every render the runner
# has ever done used whatever happened to be installed over there, which
# means the pinned `package-lock.json` in this tree described one thing and
# the renderer ran another. An `npm install` in the dev checkout, a branch
# switch, or deleting that directory to free disk would have changed the
# runner's renderer without touching the runner.
#
# It is checked at the START, because the alternative is discovering it
# four hours in: the plate pass is the first thing that needs the renderer
# and the first thing that would fail.
if [[ -L "$COMPOSER_MODULES" ]]; then
  fail "node_modules" "$COMPOSER_MODULES is a SYMLINK to $(readlink "$COMPOSER_MODULES").
The renderer would run whatever is installed in that tree, not what this
tree's package-lock.json pins. Fix: rm the link, then npm ci in
$REPO/remotion-composer."
fi
if [[ ! -d "$COMPOSER_MODULES" ]]; then
  fail "node_modules" "$COMPOSER_MODULES is missing.
Fix: npm ci in $REPO/remotion-composer (npm ci, not npm install — the
lockfile is what pins the renderer)."
fi
if [[ ! -x "$REPO/remotion-composer/node_modules/.bin/remotion" ]]; then
  fail "node_modules" "$COMPOSER_MODULES exists but has no remotion binary.
A partial install renders nothing. Fix: npm ci in $REPO/remotion-composer."
fi
say "node_modules: real directory, remotion present"

# ── one run at a time ────────────────────────────────────────────────────
if ! mkdir "$LOCK" 2>/dev/null; then
  owner="$(cat "$LOCK/pid" 2>/dev/null || echo unknown)"
  if kill -0 "$owner" 2>/dev/null; then
    say "a run is already going (pid $owner) — exiting"
    exit 0
  fi
  say "stale lock from pid $owner — taking it"
  rm -rf "$LOCK" && mkdir "$LOCK"
fi
echo $$ > "$LOCK/pid"
#: THIS run. A wall-cap watchdog checks that this process is still alive
#: before it signals anything: `$$` inside the watchdog's subshell is this
#: same number, so it has to be captured where it cannot be mistaken for the
#: subshell's own. An orphan from a dead run answers `kill -0` with failure
#: and exits without touching a recycled pid.
RUNPID=$$
cleanup() { rm -rf "$LOCK"; }
trap cleanup EXIT

# ── keep the Mac awake for the whole thing ───────────────────────────────
caffeinate -dimsu -w $$ &
CAFFEINE=$!
say "awake (caffeinate $CAFFEINE)"

# ── 1. which film ────────────────────────────────────────────────────────
#
# AN UNFINISHED FILM IS FINISHED BEFORE A NEW ONE IS STARTED, and this is
# not a convenience. The topic picker excludes any subject that already has
# a directory under projects/ — a second line of defence added on
# 2026-11-06 so a published film could not be re-made. That defence means a
# re-fire after a mid-run death does NOT pick the film back up: it sees
# projects/king-tut, rules King Tut out, and starts a different film from
# research. The approved script, the scene plan, the asset bank, the edit
# decisions and a 235 MB finished audio mix would all have been left on
# disk, and the human's approval spent for nothing.
if [[ -z "$RESUME" && -z "$BRIEF" && "$NEW_FILM" != "1" ]]; then
  RESUME="$("$PY" "$REPO/scripts/unfinished_film.py" 2>/dev/null || true)"
fi

#: The picker writes THREE briefs and the chain used to read only the first.
#: It reads them in turn now, because a topic with nothing disputed in it is
#: a thing the angle gate discovers at 20:00 on a Friday and there has to be
#: a film on Monday.
MAX_TOPICS_PER_RUN=3

brief_entity() {  # the nth brief's entity, or empty when there is no nth
  "$PY" -c "
import json, sys
b = json.load(open('$BRIEF'))
briefs = b['briefs'] if isinstance(b, dict) else b
i = int(sys.argv[1])
print(briefs[i]['entity'] if 0 <= i < len(briefs) else '')
" "$1"
}

slug_of() { printf '%s' "$1" | tr '[:upper:] ' '[:lower:]-' | tr -cd 'a-z0-9-'; }

is_blacklisted() {
  local needle="$1" file="$REPO/artifacts/topic_blacklist.txt"
  [[ -f "$file" ]] || return 1
  grep -qiFx -- "$needle" "$file"
}

if [[ -n "$RESUME" ]]; then
  SLUG="$RESUME"
  [[ -d "$REPO/projects/$SLUG" ]] \
    || fail "resume" "no project at projects/$SLUG — nothing to resume"
  TOPIC="$("$PY" -c "
import json, sys
try:
    print(json.load(open('$REPO/projects/$SLUG/project.json'))['title'])
except Exception:
    print('$SLUG')
")"
  say "resuming the unfinished film: $SLUG  ($TOPIC)"
  say "         pass --new to start a different film instead"
  "$PY" "$REPO/scripts/resume_state.py" --project "$SLUG" 2>&1 | sed 's/^/         /'
  notify "<b>Weekly run resuming an unfinished film</b>
film: $TOPIC
project: <code>$SLUG</code>
code: <code>$RUN_ON @ $RUN_HEAD</code>
power: ${RUN_POWER:-unknown} ${RUN_CHARGE:-}

Finished stages are not rebuilt. The script is already approved; it will not
be rewritten and you will not be asked to approve it again.

log: $LOGDIR"
else
  if [[ -z "$BRIEF" ]]; then
    say "picking a topic"
    "$PY" "$REPO/scripts/pick_topic.py" --top 3 --candidates 14 \
      > "$LOGDIR/pick_topic.log" 2>&1 \
      || fail "topic picker" "$(tail -5 "$LOGDIR/pick_topic.log")"
    BRIEF="$REPO/artifacts/topic_briefs.json"
  fi
  TOPIC_INDEX=0
  TOPIC="$(brief_entity "$TOPIC_INDEX")"
  [[ -n "$TOPIC" ]] || fail "topic picker" "no eligible topic"
  SLUG="$(slug_of "$TOPIC")"
  say "topic: $TOPIC  (project $SLUG)"
  notify "<b>Weekly run started</b>
topic: $TOPIC
code: <code>$RUN_ON @ $RUN_HEAD</code>
power: ${RUN_POWER:-unknown} ${RUN_CHARGE:-}
log: $LOGDIR"
fi

stage_preamble() {
  local stage="$1" cap="$2" skill="$3"
  cat <<PRE
You are the $stage stage of projects/$SLUG, and nothing else.

YOUR CONTRACT IS docs/STAGE_CONTRACT.md. Read it, and read it INSTEAD of
AGENT_GUIDE.md: that file is 48 KB written for an agent driving a whole
production conversationally, and a single stage pays for every byte of it
again on every turn.

FIRST, before anything else, run this and obey what it says:

    .venv/bin/python scripts/resume_state.py --project $SLUG

A stage it marks [x] is FINISHED. Read its artifact and carry on. Do not
rebuild it.

YOU HAVE $cap TURNS. At the cap this stage FAILS and is not resumed. If you
are going to run out, stop and write what you have with a note of what is
missing: a partial artifact can be re-entered, a stage that dies mid-thought
leaves nothing. Spending turns on a loop is what the cap is for — the stage
this replaced edited one file it had written itself 48 times and read it
back 13 times.

READ THESE, AND NOT MORE:

    .venv/bin/python scripts/playbook_digest.py --stage $stage
    skills/pipelines/narrated-documentary/$skill

The playbook is 44 KB of twenty-three sections and this stage uses a
handful; the digest is generated from the same file so it cannot drift. Read
a SLICE of a large artifact with python, never \`cat\`: scene_plan.json is
329 KB, edit_decisions.json 288 KB and render_props.json 425 KB on a real
film, and reading one whole costs you 80–110 K tokens on every later turn.

DO NOT edit lib/, scripts/, schemas/, styles/, remotion-composer/src/ or
config.yaml. The runner refuses to start when they are dirty, so an edit
here stops next week's run — the 2026-11-06 stages left seven such files
modified and the next run refused. If shared code is wrong, and twice now it
genuinely has been, SAY SO IN YOUR CLOSING REPORT with the file, the line
and the cause, and work around it.

AUTO-APPROVE YOUR OWN GATE, UNLESS YOU ARE THE SCRIPT STAGE.
pipeline_defs/narrated-documentary.yaml marks scene_plan and assets
human_approval_default: true, and lib/checkpoint.py refuses to write a gated
stage \`completed\` without human_approved=True. Those gates are bookkeeping
and yours to pass.

THE SCRIPT GATE IS NOT. It is the only human gate in this pipeline and it is
the one thing in the run a person actually decides. If you are the script
stage, write your checkpoint \`awaiting_human\` and DO NOT pass
--human-approved:

    .venv/bin/python scripts/write_checkpoint.py --project $SLUG \\
        --stage script --artifact script --status awaiting_human

A stage that writes human_approved=True on the script gate has approved its
own script. On 2026-11-11 one did, and the run walked straight past the gate
into the scene plan and the asset stage, spending \$24 on a film nobody had
read. The runner records the human's approval itself, after the human gives
it.

WRITE YOUR CHECKPOINT WITH THIS COMMAND. Do not author a script to do it:

    .venv/bin/python scripts/write_checkpoint.py --project $SLUG \\
        --stage $stage --artifact <name> --human-approved

A bare artifact name resolves to projects/$SLUG/artifacts/<name>.json, the
flag is repeatable, the stage's canonical artifact is added for you if you
forget it, and the project is initialised if nothing has made it yet. It
validates against the artifact's schema and REFUSES with the validator's own
message rather than writing something the next stage cannot read.

The 2026-11-11 research stage finished its brief at turn 44 of 62 and then
spent 27% of its cap failing to write a checkpoint, because this command did
not exist and a library call is a program. So write your checkpoint and say
in your closing report what a reviewer would have wanted to look at.

For every stage EXCEPT the script stage that means \`completed\` with
human_approved=True, because a checkpoint left \`awaiting_human\` stops the
film: the next stage reads resume_state.py, does not see yours as finished,
and builds it again. The script stage is the exception and writes
\`awaiting_human\` ON PURPOSE — stopping there is what the gate is for, and
the runner records the approval once a person gives it.

DO NOT render the film and do not wait for a render. That is not a stage.
PRE
}

# $1 stage  $2 cap  $3 director skill  $4 what this stage must produce
pipeline_stage() {
  local stage="$1" cap="$2" skill="$3" body="$4"
  if stage_done "$stage"; then
    say "$stage: already finished — skipping"
    return 0
  fi
  if [[ "$DRY_RUN" == "1" ]]; then
    say "dry run: skipping the $stage stage"
    return 0
  fi
  require_power "the $stage stage"
  say "$stage (claude -p, $cap turns)"
  claude_stage "$stage" "$LOGDIR/${stage}_stage" \
    "$(stage_preamble "$stage" "$cap" "$skill")

$body" "$cap" \
    || fail "$stage stage" "$(stage_evidence "$LOGDIR/${stage}_stage")"

  # A CHECKPOINT IS WRITTEN WHEN THE ARTIFACT HAS STOPPED CHANGING, NEVER
  # MID-STAGE. A stage may checkpoint whenever it likes — run #5's assets
  # stage did it 33 minutes before it stopped working — so the runner
  # reconciles AFTER the stage has exited, when the artifact's bytes are
  # final. A stale checkpoint is replaced; a fresh one is left alone.
  local reconcile_out
  if reconcile_out="$(reconcile_stage "$stage")"; then
    [[ "$reconcile_out" == *FRESH* ]] || say "$reconcile_out"
  else
    say "$reconcile_out"
    fail "$stage stage" "the stage exited 0 but its artifact is missing or
does not validate against its schema:

$reconcile_out"
  fi
}

# ── 2. research, proposal, script — THREE STAGES, THREE CAPS ─────────────
#
# They were one `claude -p` with one cap of 60 and it could not finish. The
# 2026-11-11 rehearsal, with the voice lint in place, spent transcript turns
# 7–34 on research and 36–66 on the proposal, wrote its first script at turn
# 77, and hit the cap at 61 SDK turns with the cold open and act 1 written
# and acts 2, 3, 4 and the outro empty. The prose it did write was good —
# three blocking violations in 73 sentences against a budget of six — so the
# rules were never the problem. The bundling was.
#
# Each stage now starts from an EMPTY CONTEXT and reads the previous stage's
# DIGEST, not its transcript. That is the saving: a context that carried the
# research conversation into the proposal and both into the script was paying
# 57 K tokens a turn for conversation it could have read in 4 KB.

# ── 2. research, and the TOPIC HAS TO HAVE AN ANGLE ─────────────────────
#
# THE CHAIN SURVIVES A TOPIC WITH NOTHING DISPUTED IN IT, because the only
# other option is no film. The angle gate can only run after research, so
# this is discovered around 20:00 on a Friday — and "re-fire on Saturday"
# was the first answer here, which is a week of the channel spent on a
# subject the gate was always going to refuse.
#
# So the loop is HERE, at the runner, and not inside a stage. A stage knows
# about one project and cannot choose a different subject; the runner owns
# the topic. Research runs, the gate answers, and on exit 3 — nothing
# contested in the whole brief — the entity is blacklisted and the next
# brief becomes the film. Three topics at most, because each one is a full
# research stage and the night is not infinite.
#
# Exit 1 is NOT this. A brief that holds thirteen contested claims and
# names none of them in `disputed` is a stage that did not finish, and the
# next topic would not fix it. See check_channel_angle.py.
TOPIC_TRY=1
while :; do

pipeline_stage research "$TURNS_RESEARCH" research-director.md \
"Produce projects/$SLUG/artifacts/research_brief.json for this subject, and
stop.

Subject:   $TOPIC
Brief:     $BRIEF  (take the first brief — the angle, the recurring words
           and the source titles are the starting point, not the answer)

IF THE BRIEF CARRIES A \`backlog_pack\`, SEED YOURSELF FROM IT. The topic came
from the curated backlog rather than from the Shorts ledger, and the pack
holds two things worth starting from: \`whats_disputed\`, one paragraph naming
the open question, and \`sources\`, a handful of URLs somebody has read.

They are STARTING POINTS AND NOTHING MORE. Fetch every one of them yourself.
Every claim you put in the brief is fetched, read and given its own
\`source_url\` exactly as it would be for any other subject — a line copied out
of \`whats_disputed\` with the pack cited as its source is not a sourced claim,
it is a claim about the pack. Go past those sources; they are the floor of
the research, not its ceiling. The angle gate judges what you write with no
knowledge of where the topic came from.

The pack also carries \`imagery\` and \`risk\`. Read them. They are the
reasons this topic was ranked where it was, and a brief that contradicts
them without saying so is a brief that has not checked.

Validate it against schemas/artifacts/research_brief.schema.json.

EVERY DATA POINT NEEDS AN EXPLICIT \`id\` AND A \`source_url\`. The script
stage cites those ids and the fact gate resolves them: easter-island shipped
citing fifty-four ids against a fifteen-entry ledger, and forty-two of them
had never existed. An id you do not write here is a sentence that cannot be
written later.

Mark a contested claim contested rather than asserting it. The register of
this channel is a researcher reading rival accounts and refusing to pick,
and that only works if the brief knows which accounts are rivals.

AND THE ANGLE IS A SECTION OF THE BRIEF, NOT A TONE.

\`disputed\` carries at least five entries, each naming a \`claim_id\` from
your own data_points and a \`kind\`, one of:

    official_account_contradicted   an official account later contradicted
                                    by documents
    rejected_by_mainstream          a claim by a named investigator, witness
                                    or researcher that the mainstream rejects
    left_out_of_popular_tellings    a fact in the primary record that popular
                                    tellings leave out
    unexplained                     an unexplained detail with no settled
                                    answer

The claim it names must carry \`contested: true\` and a \`source_url\`, so a
theory is always traceable to whoever said it. Ids rather than fresh text
because the fact gate's ledger IS data_points, and a second namespace is a
citation that resolves in one gate and not the other.

IF THE SUBJECT HAS FEWER THAN FIVE, SAY SO AND STOP. That is an answer, not
a failure: this channel is what is disputed, hidden or unexplained about a
subject, and a subject with four threads would spend an act on padding.
Measured on the films so far — they-said-it 0 contested of 43 claims,
easter-island 0 of 83, king-tut 16 of 53, atomic-bombings 13 of 33 — the
first two are the ones this rule exists to stop.

Write the checkpoint and STOP. Do not write a proposal and do not write a
word of script."

# ── every source_url, resolved — A RUNNER STEP, NOT THE STAGE'S WORK ─────
#
# THE LEXICON LESSON, APPLIED A SECOND TIME. Checking a list of URLs is
# deterministic work with no judgement in it, and the 2026-11-11 research
# stage spent two of its turns — on a cap with one turn of margin — being
# DENIED `curl` twice while trying to do it in the shell. An allow-listed
# `curl` is an allow-listed arbitrary fetch, so the denial was right and the
# work was in the wrong place.
#
# NOT FATAL, for the same reason the lexicon is not: a dead source_url is a
# source problem and the fix is a different source, which is a judgement. It
# is reported loudly to somebody who is about to be asked for a gate reply
# anyway, and the film carries on. The research director no longer asks for
# it; see skills/.../research-director.md.
if [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  say "checking every source_url resolves"
  if ! runner_step check_urls nonfatal \
        "$PY" "$REPO/scripts/check_urls.py" --project "$SLUG"; then
    notify "<b>the brief has source URLs that do not resolve</b>
film: $SLUG

<pre>$(grep -vE '^(ok|  ok) ' "$LOGDIR/check_urls.log" | head -12)</pre>

The film CARRIES ON. A dead source_url is a claim that cannot be defended at
the fact gate, and the fix is a different source rather than a retry, so it
is a judgement and not the runner's to make.

projects/$SLUG/artifacts/research_brief.json has the rest."
  fi
fi

# ── the angle, or the next topic ─────────────────────────────────────────
if [[ "$SMOKE" == "1" || "$DRY_RUN" == "1" ]]; then
  say "${DRY_RUN:+dry run}${SMOKE:+smoke}: skipping the channel angle gate"
  break
fi

ANGLE_OUT="$("$PY" "$REPO/scripts/check_channel_angle.py" \
               --project "$SLUG" --stage research 2>&1)"
ANGLE_RC=$?
if [[ "$ANGLE_RC" == "0" ]]; then
  say "channel angle: $(printf '%s' "$ANGLE_OUT" | grep -E 'usable_disputed' | tr -d ' ')"
  break
fi
if [[ "$ANGLE_RC" != "3" ]]; then
  # The brief holds contested claims and did not name them: the stage did
  # not finish. A different topic cannot fix that.
  fail "research (channel angle)" "$ANGLE_OUT"
fi

# Exit 3: nothing contested in the WHOLE brief. The topic is the problem.
printf '# %s: no disputed thread, blacklisted by the angle gate\n%s\n' \
  "$(date +%Y-%m-%d)" "$TOPIC" >> "$REPO/artifacts/topic_blacklist.txt"
say "channel angle: $TOPIC has nothing disputed in it — blacklisted"
printf '%s\n' "$ANGLE_OUT" | sed 's/^/         /'

if [[ -n "$RESUME" ]]; then
  fail "research (the topic has no angle)" "$ANGLE_OUT

This run was resuming $SLUG, so there is no next topic to take. $TOPIC is
blacklisted; start a new film with --new."
fi

if (( TOPIC_TRY >= MAX_TOPICS_PER_RUN )); then
  fail "research (no topic had an angle)" "$MAX_TOPICS_PER_RUN topics tried
and not one had five disputed threads in it. All of them are now in
artifacts/topic_blacklist.txt, so next week's picker starts somewhere else.

This is the picker's shortlist being wrong, not the gate: three subjects in
a row with nothing contested means the candidate pool needs looking at."
fi

# The next brief that is not itself blacklisted.
NEXT_TOPIC=""
while :; do
  TOPIC_INDEX=$((TOPIC_INDEX + 1))
  NEXT_TOPIC="$(brief_entity "$TOPIC_INDEX")"
  [[ -z "$NEXT_TOPIC" ]] && break
  if is_blacklisted "$NEXT_TOPIC"; then
    say "         $NEXT_TOPIC is blacklisted as well — skipping"
    continue
  fi
  break
done
if [[ -z "$NEXT_TOPIC" ]]; then
  fail "research (no topic had an angle)" "The picker's shortlist is
exhausted after $TOPIC_TRY topic(s): every brief it wrote is either
blacklisted or has no disputed thread.

Re-fire the run — the picker will build a new shortlist, and the entities
tried tonight are blacklisted so it will not offer them again."
fi

TOPIC="$NEXT_TOPIC"
SLUG="$(slug_of "$TOPIC")"
TOPIC_TRY=$((TOPIC_TRY + 1))
say "topic $TOPIC_TRY of $MAX_TOPICS_PER_RUN: $TOPIC  (project $SLUG)"
notify "<b>Taking the next topic ($TOPIC_TRY of $MAX_TOPICS_PER_RUN)</b>
The last subject had nothing disputed in it, so there is no film in it for
this channel.

dropped: $(printf '%s' "$ANGLE_OUT" | grep -E 'contested_claims' | tr -d ' ')
now: $TOPIC
project: <code>$SLUG</code>
log: $LOGDIR"

done

pipeline_stage proposal "$TURNS_PROPOSAL" proposal-director.md \
"Produce projects/$SLUG/artifacts/proposal_packet.json and decision_log.json
from the research brief, and stop.

READ THE BRIEF AS A DIGEST, NOT WHOLE. It is 72 KB on a real film and most
of each data point is a URL you will never read:

    .venv/bin/python scripts/brief_digest.py --project $SLUG

Validate the packet against schemas/artifacts/proposal_packet.schema.json.

The concept you select is what the script stage will write, and it reads
your decision through scripts/proposal_digest.py — the chosen concept, its
rationale, the act structure it implies, the register, the duration and the
claim ids it rests on. Anything the writer needs must be in THOSE fields.
A decision recorded only in your closing report does not reach them.

Say which concepts you rejected and why in the decision log. A concept that
ran out of ledger before twenty minutes is the usual reason and it is worth
writing down.

THE SELECTED CONCEPT STATES ITS ANGLE IN ONE LINE.

\`angle\` is what is DISPUTED, HIDDEN OR UNEXPLAINED about this subject —
the thing the film is about, not a tone and not a mood word. Build the acts
on the brief's \`disputed\` section and name the ids you built them on in
\`disputed_grounding\`.

The standard account appears in this film as THE THING BEING QUESTIONED and
never as the thing being retold. A concept whose acts walk through what
happened, in order, with the disputes as footnotes, is refused by
scripts/check_channel_angle.py — and rightly: an encyclopaedia already
tells that version, for free, and better.

Write the checkpoint and STOP. Do not write a word of script."

# ── the acts have to rest on what is disputed ────────────────────────────
if [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  if ! ANGLE_OUT="$("$PY" "$REPO/scripts/check_channel_angle.py" \
                      --project "$SLUG" --stage proposal 2>&1)"; then
    fail "proposal (channel angle)" "$ANGLE_OUT"
  fi
  say "channel angle: $(printf '%s' "$ANGLE_OUT" | grep -E '^  angle:' | cut -c3- | cut -c1-120)"
fi

# ── 2a. the script ───────────────────────────────────────────────────────
require_power "the script stage"
PROMPT="$LOGDIR/prompt.txt"
cat > "$PROMPT" <<PROMPTEOF
$(stage_preamble script "$TURNS_SCRIPT" script-director.md)

Write projects/$SLUG/artifacts/script.json and the hero style frames to
projects/$SLUG/renders/style/, and stop. Do not render the film.

YOU DID NOT DO THE RESEARCH OR CHOOSE THE CONCEPT. Two stages did that
before you, from their own empty contexts, and you read their decisions as
DIGESTS rather than as the files:

    .venv/bin/python scripts/brief_digest.py --project $SLUG
    .venv/bin/python scripts/proposal_digest.py --project $SLUG

The digests are generated from the real artifacts, not copies, so they
cannot drift. The fact gate reads the REAL brief, so a digest can never let
an unsourced sentence through. If a digest is missing something you need,
that is a bug in the digest script — say so in your closing report and work
around it. Do not read proposal_packet.json whole: it is 31 KB and you would
carry it on every turn after.

Write the script's sections with a \`paragraphs\` list, each entry
{"text": "...", "claims": ["c07", "c12"]}. A section-level \`source_ref\`
naming a bag of ids DOES NOT COVER ANYTHING any more: it attributes a whole
act to a list, so it cannot say which sentence rests on which claim, and one
resolving id in it used to carry thirty sentences.

EVERY FACTUAL SENTENCE MUST BE ATTRIBUTED, and this is checked before the
human sees the script. A sentence carrying a date, a number, a proper noun
or a quotation needs a claim id in its PARAGRAPH's claims list, and that
claim must exist in the research brief's data_points with a source_url.

Do not invent a claim id, and do not renumber one to something that happens
to exist. If a sentence needs a source the brief does not have, cut the
sentence — you cannot add to the brief from here, because the research stage
is finished and its artifact is the ledger the gate resolves against.

AFTER EACH ACT, BEFORE WRITING THE NEXT ONE, run:

    .venv/bin/python scripts/check_claims.py --project $SLUG --section <act>

and fix everything it reports before continuing. It prints two verdicts and
both block. CLAIMS asks whether the act's citations resolve. VOICE asks
whether a voice can say it.

READ THE VERDICT FROM ITS OWN LAST TWO LINES — it prints \`CLAIMS: PASS\` or
\`CLAIMS: FAIL\` and \`VOICE: PASS\` or \`VOICE: FAIL\`. DO NOT append
\`; echo "RC=\$?"\` or any other command: \`echo\` chained after a command is
a second command, the permission layer judges it separately, and the
2026-11-11 rehearsal had exactly that denied and spent turns recovering.
One command, and read what it says.

VOICE IS A BUDGET, NOT ZERO. The whole film may carry six blocking
violations, and none at all on a landing line or over the 28-word hard
maximum. Contractions are advisory: reported, never counted. So fix the
worst and let a tendency stand — do not spend this stage's turns chasing a
clean sheet the gate does not ask for. Script-director Step 5b, "Write For
The Voice", is the rule the numbers come from.

The budget is a WHOLE-FILM number, so \`--section\` cannot judge it: run

    .venv/bin/python scripts/check_claims.py --project $SLUG

once the last act is written, for the verdict that counts.

A sentence that counts or signposts the FILM's own structure rather than
saying anything about the world — "Four questions", "The bones first" —
takes a \`[framing]\` marker inline at the head of the sentence. The gate
cannot infer it: it cannot tell "four questions", meaning the film's four
acts, from "four tablets", which is a fact. You write it, and it is
reviewable at the script gate like any other sentence you wrote.

A marker is not a licence. A [framing] sentence is skipped only if it
carries no proper noun, no number of ten or more, and no date; one that
names or counts something real is checked like any other. No more than 5% of
the film's sentences may be framing.

A THEORY IS TOLD AS A THEORY, AND IT IS ATTRIBUTED.

The brief's \`disputed\` section is what this film is about. Every sentence
resting on one of those claims says WHOSE account it is:

    "Weigall claimed ..."        not  "Weigall saw ..."
    "the declassified file shows"     not  "it was decided"
    "no one has explained why"        not  "the reason was"

Never assert a contested claim in the narrator's own voice. The register is
a researcher reading rival accounts and refusing to pick, and the moment
the narrator picks, the film is just another telling with better pictures.

And the film has to be ABOUT the disputes, not decorated with them: at
least 30% of its sentences must rest on a contested claim, counted by
scripts/check_channel_angle.py --stage script. Measured on the films so far,
king-tut reads 41.5% and atomic-bombings 48.4%, while easter-island and
they-said-it read 0.0% — the two that have no contested claim at all.
PROMPTEOF

# The owner's angle constraint, if this subject has one, as instruction
# rather than as a field three keys deep in a file. Prints nothing when
# there is no constraint.
"$PY" "$REPO/scripts/angle_brief.py" --brief "$BRIEF" >> "$PROMPT" 2>/dev/null || true

if stage_done script; then
  say "script: approved and on disk already — not rewriting it"
elif [[ "$SMOKE" == "1" ]]; then
  say "smoke: not calling claude -p"
elif [[ "$DRY_RUN" == "1" ]]; then
  say "dry run: skipping claude -p"
else
  say "writing the script (claude -p, $TURNS_SCRIPT turns)"
  claude_stage "script" "$LOGDIR/script_stage" "$(cat "$PROMPT")" "$TURNS_SCRIPT" \
    || fail "script stage" "$(stage_evidence "$LOGDIR/script_stage")"
fi

# ── 2b. is every factual sentence attributed? ────────────────────────────
require_power "the fact gate"
#
# BEFORE the human gate, not after: the gate asks a person to approve a
# script, and a script whose claims do not resolve to a sourced ledger entry
# is not a script to put in front of them.
#
# This found that easter-island's act 4 cites fourteen claim ids and that
# none of them exist — the whole act, twenty-eight factual sentences, with an
# attribution chain that pointed past the end of a fifteen-entry ledger.
if stage_done script && [[ -n "$RESUME" ]]; then
  say "fact coverage: the approved script already passed it — skipping"
elif [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  say "fact coverage ($FACT_BACKEND)"
  "$PY" "$REPO/lib/verify_fact_coverage.py" --project "$SLUG" \
    --backend "$FACT_BACKEND" --report "$LOGDIR/fact_coverage.md" \
    > "$LOGDIR/fact_coverage.log" 2>&1 \
    || fail "fact coverage" "$(tail -12 "$LOGDIR/fact_coverage.log")"
fi

# ── is the film ABOUT its angle, or decorated with it? ───────────────────
#
# Before the gate, not after: a script that fails this is a retelling, and
# nobody should be woken at 20:48 to approve one. The fact gate above says
# every factual sentence is sourced; this says enough of them rest on
# something CONTESTED. Measured on the films that existed when it was
# written: king-tut 41.5%, atomic-bombings 48.4%, easter-island 0.0%,
# they-said-it 0.0%.
if stage_done script && [[ -n "$RESUME" ]]; then
  say "channel angle: the approved script already passed it — skipping"
elif [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  if ! ANGLE_OUT="$("$PY" "$REPO/scripts/check_channel_angle.py" \
                      --project "$SLUG" --stage script \
                      --backend "$FACT_BACKEND" 2>&1)"; then
    fail "script (channel angle)" "$ANGLE_OUT"
  fi
  say "channel angle: $(printf '%s' "$ANGLE_OUT" | grep -E 'share_of_all' | tr -d ' ')"
fi

# ── 3. the human ─────────────────────────────────────────────────────────
require_power "the script gate"
#
# The smoke run stops HERE, at the gate, because everything before it is the
# part a schedule can get wrong unattended and everything after it needs a
# human anyway.
if [[ "$SMOKE" == "1" ]]; then
  say "smoke run reached the gate"
  notify "<b>smoke run reached the gate</b>
topic: $TOPIC
log: $LOGDIR/run.log
launchd ran the script, took the lock, rotated the logs and picked a topic.
No model calls, no render, nothing published."
  say "done (smoke)"
  exit 0
fi
if stage_done script && [[ -n "$RESUME" ]]; then
  # checkpoint_script.json says completed, which lib/checkpoint.py will not
  # write for a gated stage without human_approved=True, and the ONLY thing
  # that passes that flag for the script stage is the gate's own approval
  # path above. Asking again would wake someone at 10am to re-approve what
  # they approved at 20:48.
  #
  # CORRECTED 2026-11-11. This comment used to say the approval was "a fact
  # on disk, not a flag this script is trusting itself about". It was a fact
  # on disk written by the SCRIPT STAGE, because stage_preamble told every
  # stage to auto-approve its own gate and the script stage is a stage. A
  # resume then skipped the only human gate in the pipeline.
  say "script gate: already approved (checkpoint_script.json) — not asking again"
elif [[ "$DRY_RUN" == "1" ]]; then
  say "dry run: skipping the script gate (there is no script to approve)"
  say "         scripts/dry_run.py is what exercises the gate"
else
say "script gate (up to ${GATE_HOURS}h)"
ATTEMPT=1
while true; do
  "$PY" "$REPO/scripts/telegram_gate.py" \
    --project "$SLUG" \
    --script "$REPO/projects/$SLUG/artifacts/script.json" \
    --frames "$REPO/projects/$SLUG/renders/style" \
    --hours "$GATE_HOURS" --attempt "$ATTEMPT" \
    --notes-outcome "$NOTES_OUTCOME" \
    --notes-report "$LOGDIR/notes_stage.log"
  GATE=$?
  case "$GATE" in
    0)  say "approved"
        # THE HUMAN'S APPROVAL IS RECORDED HERE, BY THE RUNNER, and nowhere
        # else. telegram_gate.py writes no checkpoint, so before this the
        # only writer of human_approved=True on the script stage was the
        # script stage itself — which made the "already approved" skip below
        # reachable only by self-approval. The skip's old comment claimed the
        # approval was "a fact on disk, not a flag this script is trusting
        # itself about"; the fact on disk was written by the machine.
        "$PY" "$REPO/scripts/write_checkpoint.py" --project "$SLUG" \
          --stage script --artifact script --human-approved \
          || fail "recording the approval" \
                  "the gate was approved but the checkpoint could not be \
written, so a resume would ask again"
        break ;;
    2)  say "aborted by reply"
        record_gate_outcome "refused at the script gate"
        exit 0 ;;
    3)  say "aborted: no reply"
        record_gate_outcome "no reply at the script gate within ${GATE_HOURS}h — silence is not approval"
        exit 0 ;;
    4)  say "aborted: second round of notes"
        record_gate_outcome "a second round of notes at the script gate; one round is the limit"
        exit 0 ;;
    10) say "notes received — applying"
        ATTEMPT=2
        if [[ "$DRY_RUN" != "1" ]]; then
          # WHAT THE SCRIPT WAS, SO THE REPOST CAN TELL THE TRUTH. The notes
          # stage is allowed to REFUSE a note — on 2026-12-17 it correctly
          # refused one asking for a change the script's schema forbids —
          # and the repost went out headed "(revised)" over a script that
          # had not changed by a byte. An owner reading "(revised)" looks
          # for the change, does not find it, and approves anyway.
          SCRIPT_BEFORE="$(shasum -a 256 \
            "$REPO/projects/$SLUG/artifacts/script.json" 2>/dev/null \
            | cut -d' ' -f1)"
          claude_stage "notes" "$LOGDIR/notes_stage" \
            "Apply the notes in projects/$SLUG/artifacts/script_notes.txt
to projects/$SLUG/artifacts/script.json. Change nothing else.

Read docs/STAGE_CONTRACT.md, not AGENT_GUIDE.md. You have $TURNS_NOTES turns:
this is an edit to one file, not a stage.

IF YOU REFUSE A NOTE, SAY SO AND CHANGE NOTHING. A refusal is a legitimate
answer and the runner reports it as one: the repost will say the script is
UNCHANGED and carry your closing report, so the owner reads your reason
rather than looking for a change that is not there. Do not make a token edit
to look responsive." "$TURNS_NOTES" \
            || fail "applying notes" "$(stage_evidence "$LOGDIR/notes_stage")"
          SCRIPT_AFTER="$(shasum -a 256 \
            "$REPO/projects/$SLUG/artifacts/script.json" 2>/dev/null \
            | cut -d' ' -f1)"
          if [[ "$SCRIPT_BEFORE" == "$SCRIPT_AFTER" ]]; then
            NOTES_OUTCOME="refused"
            say "the notes stage changed NOTHING — reposting as unchanged"
          else
            NOTES_OUTCOME="applied"
          fi
        fi
        ;;
    5)  fail "script gate" "the script stage produced no script.json" ;;
    6)  fail "script gate" "the gate cannot read this chat — another process is
polling the same bot token, or a webhook is set. The documentary needs its own
bot; see the README." ;;
    *)  fail "script gate" "unexpected exit $GATE" ;;
  esac
done
fi

# ── 3a. the lexicon, which is a SCRIPT-STAGE job the assets stage was doing ─
#
# `scripts/build_narration_lexicon.py` says so in its own first line: "RUN
# THIS AT THE SCRIPT STAGE, not at synthesis. A name the voice mangles is a
# script problem with a script fix, and the cheapest moment to find out is
# while the act is still being written." It was in the ASSETS prompt, four
# stages later, as one more thing for a model to remember — and on
# 2026-12-16 the assets stage read the script, worked out that re-running it
# would erase the owner's ruling on eleven Japanese names, and refused. It
# was right, and none of that was a decision anybody needed a model for.
#
# It runs here, after the script is approved and before anything is built
# from it, as a plain step.
#
# NOT FATAL. It exits non-zero on a name it could not resolve, and the fix
# for that is a `pronunciation_guide` in the script — a person's judgement,
# not the runner's. The fallback is the raw name through the phonemizer,
# which is what every film before the lexicon existed shipped with. So an
# unresolved name is REPORTED, loudly, to somebody who is awake because they
# have just answered the gate, and the film carries on.
if [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  say "lexicon (saying each proper noun to the real voice)"
  if ! runner_step lexicon nonfatal \
        "$PY" "$REPO/scripts/build_narration_lexicon.py" --project "$SLUG"; then
    notify "<b>the lexicon has names it could not resolve</b>
film: $SLUG

<pre>$(grep -E '^  (UNRESOLVED|UNCERTAIN)' "$LOGDIR/lexicon.log" | head -12)</pre>

The film CARRIES ON — an unresolved name falls back to the raw spelling
through the phonemizer, which is what every film before the lexicon shipped
with. The fix is a <code>pronunciation_guide</code> in the script, which is
a judgement rather than a measurement.

projects/$SLUG/artifacts/lexicon.json has what it did resolve."
  fi
  say "$(grep -E 'respelled|read correctly' "$LOGDIR/lexicon.log" | tail -1)"

  # ── 3b. the names gate — one audio file, one verdict per name ───────────
  #
  # SAME SHAPE AS THE ILLUSTRATION GATE, for the same reason: a question
  # about a sound can only be answered by an ear, and nothing in the
  # pipeline has one. On 2026-12-16 the owner ruled on eleven bakumatsu
  # names by hand and had to record the verdicts as "phonetic judgement,
  # not ear" because there was no way to hear them.
  #
  # IT NEVER BLOCKS. Silence takes the closest readback — which is what
  # every film before this gate shipped with — and records that nobody
  # listened. It runs here, right after the gate reply, because that is the
  # one moment in the week somebody is known to be awake; synthesis is
  # hours away, so a late answer still lands in time.
  runner_step names_gate nonfatal \
    "$PY" "$REPO/scripts/names_gate.py" --project "$SLUG" \
    --hours "$NAMES_GATE_HOURS" \
    || say "         every name takes its closest readback, unheard"
fi

# ── 4. the film, one capped stage at a time ──────────────────────────────
#
# WHY FOUR STAGES AND NOT ONE. This was a single `claude -p` call told to go
# from the approved script to a delivered film. On 2026-11-06 that call ran
# 1,222 turns over 2h45m, grew its context to 842,269 tokens, read 388
# million cache tokens and cost $212.43 — and then hit the five-hour usage
# window one minute after the audio mix finished, with the picture never
# started.
#
# A `claude -p` stage re-reads its whole conversation on every turn, so the
# bill is the context size times the turn count: QUADRATIC IN TURNS. Of that
# $212.43, $194.04 was cache reads. The information the stage actually moved
# was 745 KB of tool output, about 190,000 tokens. It paid 388 million for
# 190 thousand.
#
# Four stages, each starting from an empty context, restart that quadratic
# four times instead of running it once to 1,222. Each has a turn cap, each
# ends by writing its artifact and stopping, and the hand-off between them
# is a file on disk — which is also what makes a mid-run death resumable.
#
# And the picture itself has NO MODEL AT ALL. scripts/render_film.py renders
# the plate, the look pass and the type pass, delivers the file AND RUNS THE
# GATES. There was never a decision in the compose stage; there was a loop
# with a sleep in it, and 65 of the render stage's tool calls were that loop.

# What a stage is told before its own instructions. Everything here is about
# NOT carrying what the other stages need.
pipeline_stage scene_plan "$TURNS_SCENE_PLAN" scene-director.md \
"Produce projects/$SLUG/artifacts/scene_plan.json from the APPROVED script at
projects/$SLUG/artifacts/script.json.

Validate it against schemas/artifacts/scene_plan.schema.json and check every
authored slot with lib/buildability.py, which validates against
remotion-composer/component-contract.json — required props, required keys on
every array item, and enum ranges per component. A slot that passes
buildability and renders with no picture is a defect worth reporting: the
contract calls a plate \`image\` and the renderer used to read only
\`backgroundImage\`.

Write the checkpoint and STOP. Do not generate or acquire a single asset."

pipeline_stage assets "$TURNS_ASSETS" asset-director.md \
"Produce the asset bank and the asset manifest for every slot the scene plan
asks for: projects/$SLUG/artifacts/asset_bank.json and asset_manifest.json,
plus the narration audio.

Use the scripts that exist rather than writing programs:
scripts/build_asset_bank.py builds the Wikimedia bank from bank_subjects,
lib/reuse_rules.py holds the one-film-one-use rule,
scripts/synthesize_narration.py synthesises the narration one segment per
beat and bakes the written air, scripts/measure_music.py measures the music
library against the playbook's bed criteria.

MUSIC COMES FROM THE SHARED LIBRARY, AND EVERY BED ENTERS IT THROUGH INGEST.
The library is lib/shared_state.music_dir() — one place, beside the ledger,
not a copy per project. measure_music.py reads it by default.

A raw download is NOT a bed. A candidate carries fades and silence at its
edges, and looping that over a span measures the silence rather than the
music: bed_cinematic_quiet reads a 46.59 dB hole as a file and 28.25 dB
through the mixer's own gate, which refuses it. So any candidate you fetch
goes through

    .venv/bin/python scripts/ingest_bed.py <file>...

which takes the longest window that holds its level, writes it to the
library with its source hash and window offsets, and REFUSES a file with no
such window of at least 90s. A refusal is an answer: Small Drama, the piano
bed run #1 used, has no steady 90s at any ceiling and reads 19.1 dB of build
against a 5 dB preference. Do not hand-trim around it.

Once a bed is in the library its hole IS a gate — measure_music.py enforces
it there rather than reporting it.

FETCH AT LEAST TWO NEW CANDIDATES FOR THIS FILM, WITH THIS:

    .venv/bin/python scripts/fetch_bed.py --project $SLUG \\
        --identifier <archive.org identifier> [--dry-run]

DO NOT REACH FOR curl OR WebFetch. Two stages have already tried and both
were right to report it as a blocker: curl is not allow-listed and cannot be
approved in an unattended session, and WebFetch caps a response at 10 MB,
which every ambient bed exceeds. fetch_bed.py is the sanctioned path and it
runs as a python script, which is already permitted.

It reads the item's licence from the metadata API BEFORE fetching any audio
and refuses anything that is not CC0, Public Domain Mark, CC BY or CC BY-SA
— every NC and ND variant is refused, because this channel is monetised and
because ingest trims whatever enters the library, which is a derivative. It
then writes the file to projects/$SLUG/assets/music/candidates/ with a
provenance record beside it (url, licence, sha256) and runs ingest_bed.py on
it for you. Read the VERDICT line:

    ingested              a new bed is in the library
    refused_licence       never offer that item again
    refused_by_ingest     the licence cleared, the music did not
    allowed_not_fetched   --dry-run only

MAKE A SHORTLIST AND SCREEN IT FIRST. --dry-run reads the licence and stops,
so ten candidates cost ten small requests and no audio; fetch only the ones
that clear. bed_intake.json names one vetted CC0 starting point from the
2026-12-16 stage: archive.org/details/CalmPills, long sustained ambient,
with the caveat that some tracks carry piano melody and will be refused by
ingest for having a build.

The library holds two beds that cleared ingest, and a film needs one per
span; picking two from two is an assignment rather than a choice, and the
criteria will often rule one out — on film #5's five distinct candidates
exactly ONE met all three. Ingest the new ones so next week starts with
more, and measure_music.py refuses an audition with fewer than four
distinct tracks.

THE LEXICON IS ALREADY BUILT. The runner derives it right after the script
gate — it is a script-stage job, which the script says in its own first line
— so projects/$SLUG/artifacts/lexicon.json is on disk before you start. Do
not run scripts/build_narration_lexicon.py; synthesize_narration.py applies
the file, and a word carrying a ruling somebody made by hand is settled.

Write the checkpoint and STOP. Do not build the edit."

# ── 3c. which unfilled slots become pictures — A RUNNER STEP ──────────────
#
# BETWEEN THE TWO STAGES ON PURPOSE. "Unfilled" is not knowable until the
# assets stage has been looking, and it has to be settled before the edit
# stage authors a text card over the top of it.
#
# The decision is arithmetic — unfilled, sourced, not an evidence slot, then
# hero / time on screen / carries-the-sentence, then the first twenty — and a
# model asked to do it spends turns re-deriving a sort order. The lexicon
# lesson, a third time. See lib/illustration_routing.py.
#
# NEVER FATAL. No routing means every unfilled slot gets the authored card it
# would have got before this existed, which is what every film up to run #7
# shipped with.
if [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  say "routing the unfilled slots (illustration or authored card)"
  runner_step route_illustrations nonfatal \
    "$PY" "$REPO/scripts/route_illustrations.py" --project "$SLUG" \
    || say "         every unfilled slot falls back to an authored card"
  say "$(grep -E '^candidates ' "$LOGDIR/route_illustrations.log" | tail -1)"
fi

pipeline_stage edit "$TURNS_EDIT" edit-director.md \
"Produce projects/$SLUG/artifacts/edit_decisions.json, the Remotion props at
artifacts/render_props.json, and the finished audio mix at
renders/mix_final.wav with its renders/mix_report.json.

WHICH UNFILLED SLOTS BECOME PICTURES IS ALREADY DECIDED. The runner wrote
projects/$SLUG/artifacts/illustration_routing.json just before you started: an
`illustration` list and an `authored_card` list, by slot id. Honour it. A slot
in `illustration` gets an illustration cut — subject, prompt, and the house
style that lib/illustration_spec.py appends — and a slot in `authored_card`
gets the card. Do not re-derive the order and do not move a slot between the
lists; the routing is arithmetic over the cap, and its `why_chosen` says what
each one was chosen for.

lib/build_render_props.py turns edit_decisions into the props Remotion
renders; lib/verify_rhythm.py says whether the edit has a rhythm or only an
average. An authored cut carries its component's props flat beside
\`type\` and needs no \`source\`.

START BY READING THE EXEMPLAR. A DELIVERED film's edit_decisions.json, as
its shape rather than its content:

    .venv/bin/python scripts/edit_decisions_digest.py --project king-tut

It prints which keys every cut carries, which are conditional and on how
many cuts, one real sourced cut and one real authored cut in full, the
component types in use, and the blocks beside \`cuts\`. The schema says
what is LEGAL; that says what is NORMAL, and it is 6 KB against the 250 KB
of the file itself — do NOT read the exemplar whole, you would carry it on
every turn after. If the digest leaves out something you need, say so in
your report: that is a bug in the digest.

The beds you mixed from stay at assets/music/candidates/trimmed/. That
directory IS an output, not a scratch space: renders/mix_report.json names
its files as the inputs of the mix, and king-tut's report could not be
followed back to them. Do not clear it.

Those FOUR artifacts and that directory are the whole hand-off, and the
reconciler checks every one of them before it will write your checkpoint —
lib/checkpoint.STAGE_OUTPUTS is the list. The next stage is NOT an agent,
it is scripts/await_render.py, which starts the render and waits with no
model open and cannot ask you for a file you did not leave. Write the
checkpoint and STOP."

# ── 4a0. did the edit use the clock the voice actually has? ─────────────
#
# THE RULE WAS PROSE UNTIL 2026-12-16. The edit director has always said the
# narration is the spine and its MEASURED timings define the timeline, and
# nothing in the repository read narration_measured.json. bakumatsu's voice
# came out at 1279.23s against a scene plan of 1199.8s — inside the 10% band,
# so no send-back — and an edit built against the planned clock would have
# ended the picture 79 seconds before the voice, passing every other gate
# there is: coverage is internally consistent against either clock, rhythm is
# a rate, and the delivery gates compare the film to its own plate.
#
# Here rather than inside the edit stage, because a stage cannot be the thing
# that checks itself, and before the illustration gate because a picture is
# not worth auditioning for a cut that sits at the wrong second.
if [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  if ! RELAY_OUT="$("$PY" "$REPO/scripts/check_narration_relay.py" \
                      --project "$SLUG" 2>&1)"; then
    fail "narration relay" "$RELAY_OUT"
  fi
  printf '%s\n' "$RELAY_OUT" | sed 's/^/         /'
fi

# ── 4a. the illustration gate — after the pictures exist, before render ──
#
# THE SCRIPT GATE CANNOT APPROVE THESE AND NEVER SHOULD HAVE. It runs before
# the edit stage, so at that point no illustration has been authored for this
# film; what it posted was whatever sat in the shared library, from other
# films, and an "ok" on the script recorded them under this film's name.
# Measured 2026-11-11.
#
# THIS GATE DOES NOT BLOCK. One Telegram post per picture, a verdict per
# picture, and a refusal or a silence demotes that cut to its fallback — the
# sourced still or the authored graphic it would have been without an
# illustration. The film renders either way, which is why it is here and not
# before the human gate: nobody has to be awake for it.
if [[ "$SMOKE" != "1" && "$DRY_RUN" != "1" ]]; then
  require_power "the illustration gate"
  say "illustration gate (up to ${ILLUSTRATION_GATE_HOURS}h, never blocks)"
  "$PY" "$REPO/scripts/illustration_gate.py" --project "$SLUG" \
    --hours "$ILLUSTRATION_GATE_HOURS" \
    2>&1 | sed 's/^/         /' \
    || say "illustration gate: exited non-zero — every picture falls back"
else
  say "${DRY_RUN:+dry run}${SMOKE:+smoke}: skipping the illustration gate"
fi

# ── 4b. depth plates for the stills that earn one ────────────────────────
#
# AFTER the edit has written render_props.json and BEFORE the render reads
# it: the builder writes `depth_clip` into the props, so it has to run
# while there are still props to write into.
#
# Two steps, because eligibility cannot be predicted from a photograph.
# Measured 2026-11-09: the obvious predictor — how much relief the depth
# model found — ranked a real room LOWEST of 24 stills and a flat lantern
# slide HIGHEST, because Depth Anything V2 normalises per image. So the
# budget picks candidates cheaply and the parallax gate judges the RENDERED
# clip; a cut that does not earn its depth plate loses it and renders flat.
#
# NEITHER STEP MAY FAIL THE FILM. 2.5D is an improvement on a fallback that
# still works, and both scripts exit 0 for a per-cut failure by design —
# `|| true` is belt and braces for the case where one cannot start at all,
# because a missing .venv-depth must not cost a week's film.
if [[ "$DRY_RUN" != "1" ]] && [[ -x "$REPO/.venv-depth/bin/python" ]]; then
  say "depth plates"
  "$PY" "$REPO/scripts/build_25d_cuts.py" --project "$SLUG" --all \
    > "$LOGDIR/depth_build.log" 2>&1 || true
  "$PY" "$REPO/scripts/verify_25d_cuts.py" --project "$SLUG" \
    > "$LOGDIR/depth_gate.log" 2>&1 || true
  say "$(tail -1 "$LOGDIR/depth_build.log" 2>/dev/null)"
  say "$(grep -E '^  [0-9]+ kept' "$LOGDIR/depth_gate.log" 2>/dev/null | tail -1)"
elif [[ "$DRY_RUN" != "1" ]]; then
  # Named rather than skipped in silence: the preflight checks for this,
  # and a film that quietly stopped getting depth plates is a regression
  # nobody would see.
  say "depth plates: SKIPPED, no .venv-depth in $REPO (see docs/PREFLIGHT.md)"
fi

# ── 4c. the picture: no model, no context, no usage limit ────────────────
require_power "the render"
if [[ "$DRY_RUN" == "1" ]]; then
  say "dry run: skipping the render"
else
  # Checked here, cheaply, rather than discovered by render_film.py after
  # the waiter has already started: "no mix at ..." is the right error but
  # the wrong place for it.
  # Asked of lib/checkpoint.STAGE_OUTPUTS rather than a list written out
  # here. This check used to name two paths — render_props.json and
  # mix_final.wav — of the five the edit stage owes, so a film could reach
  # the render missing its mix_report or the trimmed beds its own report
  # names as inputs. Two copies of "what the edit stage produces" is one
  # copy too many; the declaration is the only one.
  if ! MISSING="$("$PY" "$REPO/scripts/reconcile_checkpoint.py" \
                    --project "$SLUG" --stage edit --outputs-only 2>&1)"; then
    fail "render" "the edit stage did not leave its full hand-off:

$MISSING

A render needs the props and the mix. Re-run the edit stage."
  fi
  # No `stage_done compose` test BEFORE the render: await_render.py answers
  # the question itself — it returns 0 immediately when render_status.json
  # says delivered and the file is there — and it costs nothing to ask.
  # The checkpoint is written AFTER it delivers (see below); compose still
  # has no agent, but "no agent" never meant "no record".
  say "rendering (no model open; the waiter makes no API calls)"
  "$PY" "$REPO/scripts/await_render.py" --project "$SLUG" \
    --timeout-hours "$RENDER_TIMEOUT_HOURS"
  RENDER_RC=$?
  case "$RENDER_RC" in
    0) say "the film is delivered and the gates passed"
       # The compose stage's artifact, from the delivered file itself. It
       # is also the PREREQUISITE for the publish checkpoint:
       # write_checkpoint.py enforces stage order, so without this one the
       # publish stage cannot be checkpointed either.
       if "$PY" "$REPO/scripts/write_render_report.py" --project "$SLUG" \
            > "$LOGDIR/render_report.log" 2>&1; then
         say "$(tail -1 "$LOGDIR/render_report.log")"
       else
         say "render_report: NOT WRITTEN — $(tail -3 "$LOGDIR/render_report.log")"
       fi
       checkpoint_stage compose render_report ;;
    2) fail "render" "still rendering after ${RENDER_TIMEOUT_HOURS}h. The
render is STILL GOING and was deliberately not killed — a render killed near
the end leaves no file and no error. Watch
projects/$SLUG/render.log, then re-fire: the run picks this film back up.
No model was open for any of it, so nothing was spent waiting." ;;
    *) assert_code_clean "render"
       fail "render" "$(tail -20 "$REPO/projects/$SLUG/render_status.json.tail" \
                        2>/dev/null || tail -20 "$REPO/projects/$SLUG/render.log" \
                        2>/dev/null || echo "the render failed and left no log")" ;;
  esac
fi

# ── 5. publish ───────────────────────────────────────────────────────────
require_power "publishing"
assert_code_clean "the render"

# ── 5pre. the listing, because NOTHING ELSE BUILDS IT ────────────────────
# publish_doc.py refuses without `artifacts/listing.json` and explains that
# "the listing is built from the project's own artifacts by the compose
# stage" — but compose has had no agent since run #4, so for five films
# nothing built it at all. On 2026-11-15 the film passed all eight delivery
# gates, posted its thumbnail, pushed its credits page, and then stopped
# dead at the upload on a file no stage owned. The build takes seconds and
# reads only artifacts the edit stage has already written.
#
# BEFORE the credits page, not after: a listing that cannot be built must
# not leave a published credits page behind for a film that never goes up.
say "listing"
if [[ -s "$REPO/projects/$SLUG/artifacts/script.json" ]]; then
  "$PY" "$REPO/scripts/build_listing.py" --project "$SLUG" \
    > "$LOGDIR/listing.log" 2>&1 \
    || fail "listing" "$(tail -10 "$LOGDIR/listing.log")"
  say "$(grep -E '^(title|description|chapters):' "$LOGDIR/listing.log" | tr '\n' ' ')"

  # ── the caption track, which nothing built either ──────────────────────
  #
  # Same gap as the listing: publish_doc uploads artifacts/captions.en.srt
  # when it is there and says "no caption file" when it is not, and nothing
  # in the chain put one there. Run #6 went out on auto-captions with its
  # word timings sitting in render_props.json.
  #
  # NOT a `fail`. A film with no readable track is a film with YouTube's
  # auto-captions, which is worse than a good sidecar and better than no
  # film — and publish_doc checks the track again before sending it, so a
  # bad one here cannot reach the channel.
  if [[ -s "$REPO/projects/$SLUG/artifacts/render_props.json" ]]; then
    say "caption track"
    if "$PY" "$REPO/lib/captions_srt.py" \
         "$REPO/projects/$SLUG/artifacts/render_props.json" \
         "$REPO/projects/$SLUG/artifacts/captions.en.srt" \
         "$REPO/projects/$SLUG/renders/final.mp4" \
         > "$LOGDIR/captions.log" 2>&1; then
      say "         $(grep -E 'cues,' "$LOGDIR/captions.log" | tail -1)"
    else
      say "         the track does not pass its own checker — "
      say "         auto-captions will stand. $(grep -c . "$LOGDIR/captions.log") line(s) in captions.log"
    fi
  fi
elif [[ "$DRY_RUN" == "1" ]]; then
  say "dry run: no script for $SLUG, so there is no listing to build"
  say "         scripts/dry_run.py is what exercises the publisher"
  say "done (dry run: topic and hand-offs only)"
  exit 0
else
  fail "listing" "no artifacts/script.json for $SLUG, so no listing can be
built and the upload would refuse. The script stage did not leave its
artifact where the chain expects it."
fi

# ── 5a. the credits page, BEFORE the upload ──────────────────────────────
# The description links to it, so it has to be live before the description
# is. See scripts/publish_credits_page.sh for why the push lives in a shell
# step rather than in the publisher.
say "credits page"
if ! "$REPO/scripts/publish_credits_page.sh" "$SLUG" \
      > "$LOGDIR/credits_page.log" 2>&1; then
  fail "credits page" "$(tail -5 "$LOGDIR/credits_page.log")"
fi
say "$(tail -1 "$LOGDIR/credits_page.log")"

say "publishing"
PUBLISH_ARGS=(--project "$SLUG")
[[ "$DRY_RUN" == "1" ]] && PUBLISH_ARGS+=(--dry-run)
"$PY" "$REPO/scripts/publish_doc.py" "${PUBLISH_ARGS[@]}" \
  > "$LOGDIR/publish.log" 2>&1 \
  || fail "publish" "$(tail -10 "$LOGDIR/publish.log")"

# The film is up; the stage that put it there says so. publish_doc writes
# `publish_log.json` — its declared artifact — immediately before this.
[[ "$DRY_RUN" == "1" ]] || checkpoint_stage publish publish_log

# ── what the film cost ───────────────────────────────────────
# Against the plan, on Saturday morning, rather than at the next usage limit.
COST=""
if [[ -s "$LOGDIR/usage.jsonl" ]]; then
  say "what this film cost"
  COST="$("$PY" - "$LOGDIR/usage.jsonl" <<'COSTEOF'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
wall = sum(r.get("wall_seconds") or 0 for r in rows)
cost = sum(r.get("cost_usd") or 0 for r in rows)
turns = sum(r.get("turns") or 0 for r in rows)
resumes = sum(1 for r in rows if (r.get("attempt") or 1) > 1)
for r in rows:
    print(f"  {r['stage']:<8} attempt {r.get('attempt',1)}  "
          f"{r.get('wall','?'):>7}  {r.get('turns','?')} turns  "
          f"${r.get('cost_usd') or 0:.2f}")
print(f"  {'TOTAL':<8}            {int(wall)//3600}h{(int(wall)%3600)//60:02d}m  "
      f"{turns} turns  ${cost:.2f}"
      + (f"  ({resumes} resumed after a usage limit)" if resumes else ""))
COSTEOF
)"
  printf '%s\n' "$COST"
fi

assert_code_clean "publish"
say "done"
notify "<b>Weekly run finished</b>
topic: $TOPIC
$(tail -3 "$LOGDIR/publish.log")

<b>cost</b>
<pre>$COST</pre>"
