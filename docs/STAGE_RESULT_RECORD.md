# A stage that is killed must still say what it did

Merge-week item, written 2026-12-16 after `scene_plan_stage.json` was the
**fifth** 0-byte result record.

## The five

| date | stage | what was lost |
|---|---|---|
| 2026-11-11 | assets | turns, cost, stop reason |
| 2026-11-13 | assets | turns, cost, stop reason |
| 2026-11-20 | assets | turns, cost, stop reason |
| 2026-11-27 | script | the whole hour — see `logs/2026-11-27/script_stage.log` |
| 2026-12-16 | scene_plan | 21.5s, and the $0.598 it cost |

The first three were a TERM followed by ten seconds and then a KILL, and
the fix was to wait thirty seconds for the PROCESS TO EXIT rather than for
the file to appear. That fix is correct and it is not enough: on
2026-11-27 the script stage was TERM'd at its wall cap and the thirty
seconds elapsed with the process still alive, so it was KILLed and wrote
nothing; on 2026-12-16 the scene_plan stage was killed by something
external at 21.5 seconds and wrote nothing either.

So the grace period is the wrong lever. It buys time for an exit path that
does not exist: `claude -p --output-format json` writes its result record
to stdout **once, at the end of a clean run**, and there is no partial
form of it. A stage that does not reach the end has no figures at all, and
"not because the stage was cheap but because nothing was written" is now
printed in five stage logs.

## What the evidence shows is recoverable

The figures are not gone. They are in the session transcript, which the
CLI flushes on the way out even when it is signalled. The 2026-12-16
scene_plan transcript — `b9a35b14-2e49-437f-adfb-3a2890f24293.jsonl`, under
`~/.claude/projects/-Users-mac-Developer-wak3up-docs-runner/` — ends with:

```json
{"type": "cost-state", "totalCostUSD": 0.59787, "totalAPIDuration": 16447,
 "totalDuration": 21469, "modelUsage": {"claude-opus-5": {"outputTokens": 1253,
 "thinkingTokens": 284, "cacheReadInputTokens": 146490,
 "cacheCreationInputTokens": 49326, "costUSD": 0.59787}}}
```

That is every field `stage_usage.py` reports, written by the process that
was about to die. The 2026-11-27 script stage has the same record. The
runner is reading the one channel that goes silent under a signal and
ignoring the one that does not.

## The fix

Two parts, and the first is what makes the second possible.

1. **Name the session before the stage starts.** `claude_stage` generates a
   uuid and passes `--session-id`, so the transcript's path is known in
   advance instead of having to be guessed from mtimes. Record it in the
   usage ledger whether the stage finishes or not — a stage with a
   `session_id` can always be audited later; the five above cannot, because
   the id was only ever in the result record that was never written.

2. **Fall back to the transcript when stdout is empty.** `stage_usage.py`
   reads `$base.json` as it does now, and when that file is 0 bytes — or
   has no `result` — it reads the last `cost-state` record from the named
   transcript and reports those figures, tagged `source: "transcript"` so
   nobody mistakes a reconstruction for the CLI's own word. Turn count
   comes from the distinct assistant `message.id`s, which is what had to be
   counted by hand to establish that the 2026-11-27 script stage used 147
   turns against a 120-turn cap.

Neither part touches what the runner DECIDES. `reconcile_checkpoint.py`
still rules on the artifact, and a killed stage still fails. This only
stops the bookkeeping going blank at the one moment it is most wanted.

## The control

The three existing 0-byte cases were all discovered after the fact, which
is why the same hole survived three fixes. So the test kills a stage on
purpose:

`tests/automation/test_result_record_survives_a_kill.py`

- start a fake `claude` that writes a transcript with a `cost-state`
  record and then sleeps past its wall cap, so the watchdog TERMs it and
  then KILLs it exactly as it did on 2026-11-27;
- assert `$base.json` is 0 bytes — the control's precondition, and the
  thing that must stay reproducible, or the test is passing for the wrong
  reason;
- assert the usage ledger row nonetheless has a non-null `cost_usd`,
  `turns` and `session_id`, and `source == "transcript"`;
- assert the stage still **fails**, so the fallback cannot be mistaken for
  a stage that finished;
- and a negative: delete the transcript, re-run, and assert the row is
  null again with a `why` naming the missing file — a fallback that
  silently invents zeros is worse than a blank.

The precondition assertion is the part the three earlier fixes did not
have. A test that only checks the ledger is full would pass if the kill
stopped happening, and then the next kill would find the hole open again.
