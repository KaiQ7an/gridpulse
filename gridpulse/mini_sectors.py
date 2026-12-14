"""Resolve repeated purple flags without changing the recorded loop colours."""

from collections import defaultdict
from math import isfinite


def purple_holders(laps):
    """For each contested loop, identify the latest lap in session time.

    Input rows are (UTC start in ms, sector seconds, loop colours). OpenF1
    gives no individual loop times. Use the order at both sector boundaries
    as an estimate. Leave the holder unknown when those orders disagree.
    """
    flags = [defaultdict(list) for _ in range(3)]
    for idx, (start, sectors, segments) in enumerate(laps):
        for sec, values in enumerate(segments[:3]):
            duration = sectors[sec]
            end = None
            if (start is not None and isfinite(start) and duration is not None
                    and isfinite(duration) and duration > 0):
                end = start + round(duration * 1000)
            for slot, code in enumerate(values):
                if code == 2051:
                    flags[sec][slot].append((idx, start, end))
            start = end

    holders = [{}, {}, {}]
    for sec, loops in enumerate(flags):
        for slot, rows in loops.items():
            if len(rows) < 2:
                continue
            holders[sec][slot] = None
            if any(end is None for _, _, end in rows):
                continue
            last = max(rows, key=lambda row: row[2])
            if all(start < last[1] and end < last[2] for idx, start, end in rows if idx != last[0]):
                holders[sec][slot] = last[0]
    return holders
