"""Watching what a stack did, without reading a single word the user said.

The recorder (`jinx_runtime.metrics`) writes one line per event: numbers only, bounded in size, and
never able to raise. This package adds the reading half — the numbers a person actually wants when
something feels slow: how many turns, how slow the first word was, how often the model swapped, how
much of the prompt was memory.

It is packaged separately because "diagnose your own stack" is useful to anyone running a local
model, and because a diagnostic that can call the product is a diagnostic nobody can trust.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from jinx_runtime.util import clip


def read(file) -> list:
    """Every readable event in a metrics file, oldest first. Damaged lines are skipped, not fatal."""
    target = Path(file)
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            out.append(entry)
    return out


def _percentile(values, share):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(share * (len(ordered) - 1)))))
    return ordered[index]


def summary(events, slow_ms=1500) -> dict:
    """The numbers: counts, the first-word distribution, model switches, and where the prompt goes."""
    turns = [e for e in events if e.get("kind") == "turn"]
    first_word = [e["first_word_ms"] for e in turns if isinstance(e.get("first_word_ms"), (int, float))]
    search_ms = [e["search_ms"] for e in turns if isinstance(e.get("search_ms"), (int, float))]
    prompt = [e["prompt_tokens_estimated"] for e in turns
              if isinstance(e.get("prompt_tokens_estimated"), (int, float))]
    models = Counter(e.get("model") for e in events if e.get("kind") == "model" and e.get("model"))
    kinds = Counter(e.get("kind") for e in events)
    return {
        "events": len(events),
        "kinds": dict(kinds),
        "turns": len(turns),
        "first_word_ms": {"p50": _percentile(first_word, 0.50), "p95": _percentile(first_word, 0.95),
                          "worst": max(first_word) if first_word else None},
        "slow_turns": sum(1 for ms in first_word if ms >= slow_ms),
        "search_ms": {"p50": _percentile(search_ms, 0.50), "p95": _percentile(search_ms, 0.95)},
        "prompt_tokens": {"p50": _percentile(prompt, 0.50), "largest": max(prompt) if prompt else None},
        "models": dict(models),
        "memory_incomplete": sum(1 for e in turns if e.get("memory_complete") is False),
    }


def lines(report, width=78) -> list:
    """The report as a person reads it, one fact per line."""
    fw = report["first_word_ms"]
    if not report["turns"]:
        return ["No turns have been recorded yet."]
    first = (f"turns:    {report['turns']} ({report['slow_turns']} slower than 1.5 s to the first word)")
    speed = (f"first word: p50 {fw['p50']:.0f} ms, p95 {fw['p95']:.0f} ms, worst {fw['worst']:.0f} ms"
             if fw["p50"] is not None else "first word: not recorded")
    search = (f"memory:   p50 {report['search_ms']['p50']:.0f} ms"
              f"{', ' + str(report['memory_incomplete']) + ' turns searched by words only' if report['memory_incomplete'] else ''}"
              if report["search_ms"]["p50"] is not None else "memory:   not recorded")
    prompt = (f"prompt:   p50 {report['prompt_tokens']['p50']} tokens, largest {report['prompt_tokens']['largest']}"
              if report["prompt_tokens"]["p50"] is not None else "prompt:   not recorded")
    models = "models:   " + (", ".join(f"{n} ({c})" for n, c in sorted(report["models"].items(), key=lambda x: -x[1]))
                             if report["models"] else "no switch recorded")
    return [clip(line, width) for line in (first, speed, search, prompt, models)]


def main(argv=()) -> int:
    """`python -m jinx_observe [file]` — the report for one metrics file, or the default one."""
    from jinx_runtime import metrics
    target = argv[0] if argv else metrics.path()
    print(f"metrics: {target}")
    for line in lines(summary(read(target))):
        print(line)
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))
