#!/usr/bin/env python3
"""What a stage of the weekly film cost, from `claude -p --output-format json`.

A film's cost was invisible: the run log said a stage started and finished
and nothing about what it spent. With the turns and the wall clock in the
log, a week that takes four times as long as the one before is a question
somebody can ask on Saturday morning instead of discovering at the next
usage limit.

Also pulls out the agent's own closing report — the `result` field — so the
readable stage log survives the move to JSON output. The log was the most
useful artifact of the first attended run and switching output formats must
not cost it.

WHY IT READ `modelUsage` AND NOT `usage`
----------------------------------------
The 2026-11-06 render stage was recorded as

    usage: render, 2h45m wall, 1 turns, $212.43, 0 out, ERROR (success)

Three of those numbers were wrong and all three for one reason. On a result
record that ends in an api_error, `usage` and `num_turns` describe the LAST
EXCHANGE — the one that got the 429 and did nothing — while `modelUsage`
holds the session. The session was 1,222 turns, 404K output tokens and
388,077,078 cache-read tokens, which is where the $212.43 went: 91% of the
bill was re-reading the conversation. "1 turns, 0 out" made the single most
expensive stage ever run look like a no-op, and "ERROR (success)" put the
word success next to it because `subtype` stayed "success" while `is_error`
went true.

So: session totals from `modelUsage`, and CACHE READS ARE PRINTED. The cost
of this pipeline is the context re-read per turn times the number of turns,
and neither number was in the log.

    scripts/stage_usage.py <result.json> --stage script --seconds 3380
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

#: Opus 5 list price per million tokens, for the cache-read share. Used only
#: to say WHERE the money went in the printed line; the authority on what was
#: spent is `total_cost_usd`, which the vendor computes.
PER_MTOK = {"input": 5.0, "output": 25.0, "cache_read": 0.50, "cache_write_1h": 10.0}

#: Where the CLI keeps its transcripts. The result record's `num_turns` is
#: not the session's turn count when the session ended in an api_error, and
#: the turn count is the number that explains the bill — so it is counted
#: from the transcript when the transcript can be found.
#: Overridable so a test can put a transcript somewhere that is not the
#: developer's own session history. The default is the real one.
TRANSCRIPTS = Path(os.environ.get("CLAUDE_TRANSCRIPTS_DIR")
                   or Path.home() / ".claude" / "projects")


def load(path: Path) -> dict:
    try:
        blob = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return blob if isinstance(blob, dict) else {}


def hms(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"
    if seconds >= 60:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds}s"


def big(n: float | None) -> str:
    """388077078 -> '388M'. A number this size is unreadable in full."""
    if n is None:
        return "?"
    n = int(n)
    for cut, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if abs(n) >= cut:
            return f"{n / cut:.0f}{suffix}"
    return str(n)


def model_totals(blob: dict) -> dict:
    """Session token totals, summed over every model the stage used."""
    per_model = blob.get("modelUsage")
    out = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0,
           "thinking": 0, "models": []}
    if not isinstance(per_model, dict):
        return out
    for name, row in per_model.items():
        if not isinstance(row, dict):
            continue
        out["models"].append(name)
        out["input"] += row.get("inputTokens") or 0
        out["output"] += row.get("outputTokens") or 0
        out["cache_read"] += row.get("cacheReadInputTokens") or 0
        out["cache_write"] += row.get("cacheCreationInputTokens") or 0
        out["thinking"] += row.get("thinkingTokens") or 0
    return out


def transcript_turns(session_id: str | None) -> int | None:
    """How many assistant turns the session really had.

    Best effort: the transcript is the CLI's own file and may be absent,
    pruned or somewhere else. A missing count prints as the result record's
    own number rather than stopping a film.
    """
    if not session_id:
        return None
    try:
        matches = list(TRANSCRIPTS.glob(f"*/{session_id}.jsonl"))
    except OSError:
        return None
    if not matches:
        return None
    turns = 0
    try:
        with matches[0].open(errors="replace") as fh:
            for line in fh:
                if '"type":"assistant"' not in line and '"type": "assistant"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("type") == "assistant" and (row.get("message") or {}).get("usage"):
                    turns += 1
    except OSError:
        return None
    return turns or None


def transcript_path(session_id: str | None) -> Path | None:
    """Where the CLI wrote this session, if it is findable."""
    if not session_id:
        return None
    try:
        matches = list(TRANSCRIPTS.glob(f"*/{session_id}.jsonl"))
    except OSError:
        return None
    return matches[0] if matches else None


def from_the_transcript(session_id: str | None) -> dict | None:
    """The figures a KILLED stage left behind, rebuilt from its transcript.

    `claude -p --output-format json` writes its result record to stdout
    ONCE, at the end of a clean run, and there is no partial form of it. A
    stage that is TERM'd and then KILLed writes nothing at all — which is
    why `assets_stage.json` was 0 bytes on 2026-11-11, -13 and -20,
    `script_stage.json` on 2026-11-27 and `scene_plan_stage.json` on
    2026-12-16. Six records, and the 2026-11-27 script stage cost an hour
    and roughly $19 that is not written down anywhere.

    The figures were never gone. The CLI flushes a `cost-state` record into
    its session transcript on the way out even when it is signalled, and
    that record carries every field this script reports. The runner was
    reading the one channel that goes silent under a signal and ignoring
    the one that does not.

    Returns None when there is nothing to read, because a fallback that
    invents zeros is worse than a blank: three runs of the assets stage
    already read "1h00m wall, None turns, $0.00" in the ledger, which looks
    like a cheap stage and is actually an unmeasured one.
    """
    path = transcript_path(session_id)
    if path is None:
        return None
    cost_state, turns, model_usage = None, set(), {}
    try:
        with path.open(errors="replace") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if row.get("type") == "cost-state":
                    cost_state = row
                    model_usage = row.get("modelUsage") or {}
                elif row.get("type") == "assistant":
                    # DISTINCT message ids: one assistant message can appear
                    # on several lines as it streams, and counting lines
                    # counts the streaming.
                    mid = (row.get("message") or {}).get("id")
                    if mid:
                        turns.add(mid)
    except OSError:
        return None
    if cost_state is None and not turns:
        return None

    totals = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0,
              "thinking": 0}
    for entry in model_usage.values():
        if not isinstance(entry, dict):
            continue
        totals["input"] += entry.get("inputTokens") or 0
        totals["output"] += entry.get("outputTokens") or 0
        totals["cache_read"] += entry.get("cacheReadInputTokens") or 0
        totals["cache_write"] += entry.get("cacheCreationInputTokens") or 0
        totals["thinking"] += entry.get("thinkingTokens") or 0
    return {
        "session_id": session_id,
        "transcript": str(path),
        "cost_usd": (cost_state or {}).get("totalCostUSD"),
        "api_ms": (cost_state or {}).get("totalAPIDuration"),
        "turns": len(turns) or None,
        "totals": totals,
    }


def killed_by_wall_cap(result: Path, blob: dict) -> bool:
    """Did the wall watchdog stop this stage before it could report?

    The watchdog in `scripts/run_weekly.sh` touches `<base>.timedout` the
    moment it signals, and removes it later, so its presence beside an
    EMPTY result record is the whole answer. Both halves matter: a stage
    that ran over its clock and still wrote its record is a different
    thing, and is reported with its real figures.
    """
    return not blob and result.with_suffix(".timedout").exists()


def summarise(blob: dict, stage: str, seconds: float, attempt: int,
              killed_at_min: int | None = None,
              rebuilt: dict | None = None,
              session_id: str | None = None) -> dict:
    # `usage` on a result record that ended in an api_error describes the
    # failed exchange, not the session. modelUsage is the session.
    usage = blob.get("usage") or {}
    totals = model_totals(blob)
    reported = blob.get("num_turns")
    counted = transcript_turns(blob.get("session_id"))

    def pick(key: str, fallback: str) -> int | None:
        value = totals.get(key)
        return value if value else usage.get(fallback)

    cache_read = pick("cache_read", "cache_read_input_tokens") or 0
    cost = blob.get("total_cost_usd")

    # ── THE RESULT RECORD IS EMPTY AND THE TRANSCRIPT IS NOT ──────────────
    #
    # Everything above reads `blob`, which is `$base.json`. When the stage
    # was killed that file is 0 bytes and every field is None. `rebuilt` is
    # the same figures read from the session transcript, and it is used ONLY
    # to fill what is blank — never to overwrite the CLI's own word.
    source = "result-record" if blob else None
    if rebuilt:
        source = "transcript"
        cost = cost if cost is not None else rebuilt.get("cost_usd")
        counted = counted or rebuilt.get("turns")
        t = rebuilt.get("totals") or {}
        cache_read = cache_read or (t.get("cache_read") or 0)
        totals = {**t, **{k: v for k, v in totals.items() if v}}

    return {
        "stage": stage,
        "attempt": attempt,
        "wall_seconds": round(seconds, 1),
        "wall": hms(seconds),
        # The number that explains the bill, and the number the CLI reported,
        # kept apart: they disagreed by a factor of 1,222 once.
        "turns": counted or reported,
        "turns_reported": reported,
        "api_seconds": round(
            (blob.get("duration_api_ms")
             or (rebuilt or {}).get("api_ms") or 0) / 1000.0, 1),
        "cost_usd": cost,
        "input_tokens": pick("input", "input_tokens"),
        "output_tokens": pick("output", "output_tokens"),
        "cache_read_tokens": cache_read,
        "cache_write_tokens": pick("cache_write", "cache_creation_input_tokens"),
        "thinking_tokens": totals.get("thinking") or None,
        # Of the money, how much was spent re-reading the conversation. This
        # is the pipeline's dominant cost and had never been written down.
        "cache_read_usd": round(cache_read / 1e6 * PER_MTOK["cache_read"], 2),
        "context_per_turn": (int(cache_read / (counted or reported))
                             if (counted or reported) else None),
        "is_error": blob.get("is_error"),
        "subtype": blob.get("subtype"),
        # `subtype` stayed "success" on a 429, which is how the log came to
        # read "ERROR (success)". The error's own name is the useful one.
        "api_error": blob.get("api_error"),
        "terminal_reason": blob.get("terminal_reason"),
        "session_id": blob.get("session_id") or session_id,
        # WHERE THESE FIGURES CAME FROM. "transcript" means the stage was
        # killed before it could report and this row is a RECONSTRUCTION —
        # accurate, but not the CLI's own closing word, and nobody should
        # mistake one for the other.
        "source": source,
        "transcript": (rebuilt or {}).get("transcript"),
        # A stage that quietly could not run a command is the defect that
        # cost the first attended run; it is worth a column of its own.
        "permission_denials": len(blob.get("permission_denials") or []),
        # NOT A STAGE WITH NO FIGURES — a stage whose figures were never
        # written. Three runs of the assets stage read "1h00m wall, None
        # turns, $0.00" in this ledger, which looks like a cheap stage and
        # is actually an unmeasured one.
        "killed_by_wall_cap_min": killed_at_min,
    }


def line(row: dict) -> str:
    if row.get("killed_by_wall_cap_min"):
        return (f"usage: {row['stage']}, {row['wall']} wall, KILLED BY THE "
                f"WALL CAP at {row['killed_by_wall_cap_min']} min — it left "
                f"no result record, so there are no figures for it")
    bits = [f"{row['stage']}"]
    if row["attempt"] > 1:
        bits.append(f"attempt {row['attempt']}")
    bits.append(f"{row['wall']} wall")
    if row["turns"] is not None:
        # BOTH COUNTERS, ALWAYS, WHEN THEY DISAGREE. `turns` is the
        # transcript count, which is the one that explains the bill;
        # `turns_reported` is `num_turns`, which is the ONLY one --max-turns
        # measures. On 2026-12-17 this line read "edit, 36m58s wall, 339
        # turns" for a stage whose num_turns was 159 against a cap of 264,
        # and the next morning a cap was nearly derived from the 339.
        if (row.get("turns_reported") is not None
                and row["turns_reported"] != row["turns"]):
            bits.append(f"{row['turns']} turns "
                        f"({row['turns_reported']} against the cap)")
        else:
            bits.append(f"{row['turns']} turns")
    if row["cost_usd"] is not None:
        bits.append(f"${row['cost_usd']:.2f}")
    if row["output_tokens"] is not None:
        bits.append(f"{big(row['output_tokens'])} out")
    if row["cache_read_tokens"]:
        bits.append(f"{big(row['cache_read_tokens'])} cache-read "
                    f"(${row['cache_read_usd']:.2f})")
    if row["context_per_turn"]:
        bits.append(f"{big(row['context_per_turn'])}/turn")
    if row["permission_denials"]:
        bits.append(f"{row['permission_denials']} DENIED")
    if row["is_error"]:
        bits.append(f"ERROR ({row.get('api_error') or row.get('subtype')})")
    return "usage: " + ", ".join(bits)


#: How much of a denied command goes in the run log. A denied `Bash` can
#: carry a 2 KB heredoc, and the point is to recognise the command, not to
#: reproduce it.
DENIAL_WIDTH = 220


def denial_lines(blob: dict) -> list[str]:
    """Every denied tool call, with the command it was denied for.

    A COUNT IS NOT A FINDING. The run log used to say "7 DENIED" and stop,
    and the detail went only to the ledger and the report — so the three
    `curl` denials that cost the 2026-11-11 research stage two turns of a
    cap with one turn of margin were invisible until somebody opened a JSON
    file a month later. Across the 2026-12-17 rehearsal there were 17
    denials in five stages, and every one of them is a stage asking for
    something the runner should either be doing for it or refusing on
    purpose. Both of those are findings and both are now in the log.
    """
    out = []
    for denial in blob.get("permission_denials") or []:
        if not isinstance(denial, dict):
            out.append(f"  DENIED  {str(denial)[:DENIAL_WIDTH]}")
            continue
        name = denial.get("tool_name") or "(unnamed tool)"
        got = denial.get("tool_input") or {}
        if isinstance(got, dict):
            what = (got.get("command") or got.get("file_path")
                    or got.get("url") or got.get("pattern")
                    or got.get("path") or json.dumps(got, sort_keys=True))
        else:
            what = str(got)
        what = " ".join(str(what).split())
        if len(what) > DENIAL_WIDTH:
            what = what[:DENIAL_WIDTH - 1] + "\u2026"
        out.append(f"  DENIED  {name}: {what}")
    return out


def report_text(blob: dict, row: dict) -> str:
    """The agent's closing report, or — when there is none — how it ended.

    THE EMPTY FAILURE MESSAGE
    -------------------------
    This used to write the file only when `result` held a closing message.
    A stage that dies at its turn cap has `result: null`, so nothing was
    written, and `scripts/run_weekly.sh` reports a failed stage with

        tail -20 "$LOGDIR/${stage}_stage.log" || tail -20 ".err"

    On 2026-11-20 the edit stage stopped at `error_max_turns` after 82
    turns and $7.74. `edit_stage.log` did not exist, `edit_stage.err` was
    0 bytes, and the failure message was therefore EMPTY — for the most
    expensive failure of the run. The same held for the assets stage.

    So the report is always written. A stage that said nothing still ended
    somehow, and the structured fields say how: `subtype`, `num_turns`,
    `terminal_reason`, `errors` and `permission_denials` are exactly the
    things a person wants at 2am, and they are in the JSON the whole time.
    """
    text = blob.get("result")
    if isinstance(text, str) and text.strip():
        return text
    if row.get("killed_by_wall_cap_min"):
        return (
            f"The {row['stage']} stage was KILLED BY THE WALL CAP at "
            f"{row['killed_by_wall_cap_min']} minutes.\n"
            f"\n"
            f"  wall       {row.get('wall')}\n"
            f"\n"
            f"It left NO result record, so there are no turns, no cost and "
            f"no stop reason for it — not because the stage was cheap but "
            f"because nothing was written. `assets_stage.json` was 0 bytes "
            f"on 2026-11-11, -13 and -20 for exactly this reason, and the "
            f"assets stage's turn cap has therefore never been measured "
            f"against anything.\n"
            f"\n"
            f"What it DID is in the transcript and in whatever it left on "
            f"disk; the reconciler is what decides whether that is enough "
            f"for the next stage to read.\n")
    lines = [
        f"The {row['stage']} stage left no closing report. "
        f"This is what it did:",
        "",
        f"  ended      {blob.get('subtype') or 'unknown'}"
        + ("  (is_error)" if blob.get("is_error") else ""),
        f"  turns      {row.get('turns')}"
        + (f" (CLI reported {row['turns_reported']})"
           if row.get("turns_reported") != row.get("turns") else ""),
        f"  wall       {row.get('wall')}",
        f"  cost       ${(row.get('cost_usd') or 0):.2f}",
    ]
    if blob.get("terminal_reason"):
        lines.append(f"  terminal   {blob['terminal_reason']}")
    denials = blob.get("permission_denials") or []
    if denials:
        lines.append(f"  denied     {len(denials)} permission request(s)")
        lines += denial_lines(blob)
    errors = blob.get("errors") or []
    if errors:
        lines.append(f"  errors     {len(errors)}")
        for error in errors[:5]:
            lines.append(f"               {str(error)[:160]}")
    lines += ["",
              "A stage that runs out of turns has NOT finished: whatever it "
              "left on disk is half an artifact, and the reconciler is what "
              "decides whether the next stage may read it."]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("result")
    ap.add_argument("--stage", required=True)
    ap.add_argument("--seconds", type=float, required=True)
    ap.add_argument("--attempt", type=int, default=1)
    ap.add_argument("--ledger", default=None,
                    help="JSON lines file to append the row to")
    ap.add_argument("--report", default=None,
                    help="write the agent's own closing message here")
    ap.add_argument("--session-id", default=None,
                    help="the session the runner named before the stage "
                         "started. With it the transcript can be found even "
                         "when the stage was killed before writing a result "
                         "record — see docs/STAGE_RESULT_RECORD.md")
    ap.add_argument("--wall-min", type=int, default=0,
                    help="this stage's wall cap in minutes, so an empty "
                         "result record can be reported as a stage the "
                         "watchdog killed rather than as a stage with no "
                         "figures")
    args = ap.parse_args()

    result = Path(args.result)
    blob = load(result)
    killed = (args.wall_min if args.wall_min
              and killed_by_wall_cap(result, blob) else None)

    # A STAGE THAT WAS KILLED STILL SAYS WHAT IT DID. Only when stdout gave
    # us nothing usable: the CLI's own record wins wherever it exists.
    rebuilt = None
    session = args.session_id or blob.get("session_id")
    if not blob or blob.get("total_cost_usd") is None:
        rebuilt = from_the_transcript(session)

    row = summarise(blob, args.stage, args.seconds, args.attempt, killed,
                    rebuilt=rebuilt, session_id=session)
    if not blob and rebuilt is None:
        # Named, so a blank row can never be read as a cheap stage.
        row["why_no_figures"] = (
            f"the result record is empty and no transcript was found for "
            f"session {session or '(unnamed)'} — there are no figures for "
            f"this stage, not low ones")
    print(line(row))
    # THE RUN LOG NAMES THE TOOL AND THE COMMAND, not just the count —
    # owner's ruling 2026-12-17. See denial_lines().
    for denied in denial_lines(blob):
        print(denied)

    if args.ledger:
        with open(args.ledger, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    if args.report:
        Path(args.report).write_text(report_text(blob, row), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
