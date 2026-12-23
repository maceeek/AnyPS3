"""What the game runtime will do with this machine's processors, for display only.

The runtime (anyps3/host_slice.py) places its own threads when a game starts. This
module repeats its rules for reading the L3 cache groups so that the settings can
say what follows; it never places a thread and its result is never stored.
"""

import os
from pathlib import Path

SYSFS = "/sys/devices/system/cpu"
MINIMUM = 4            # CPUs needed on each side of the split
MAXIMUM = 1024         # CPU_SETSIZE
SWITCH = "ANYPS3_CACHE_SPLIT"   # read by every runtime that has the placement


def parse_cpus(text):
    """The CPUs of a list such as 0-5,12-17; ValueError when it is malformed."""
    result = set()
    for part in text.split(","):
        first, _, last = part.partition("-")
        if not first.isdecimal() or ("-" in part and not last.isdecimal()):
            raise ValueError(part)
        first, last = int(first), int(last or first)
        if last < first or last >= MAXIMUM:
            raise ValueError(part)
        result.update(range(first, last+1))
    return result


def cache_groups(allowed, root=SYSFS):
    """The allowed CPUs of each L3 cache, or None when the topology is unreadable or contradictory."""
    groups, covered = [], set()
    for cpu in sorted(allowed):
        if cpu in covered:
            continue
        directory = Path(root)/f"cpu{cpu}/cache/index3"
        try:
            if (directory/"level").read_text() != "3\n":
                return None
            shared = parse_cpus((directory/"shared_cpu_list").read_text().removesuffix("\n"))
        except (OSError, ValueError):
            return None
        if shared & covered or cpu not in shared:
            return None
        groups.append(shared & set(allowed))
        covered |= groups[-1]
    return groups


def layout(allowed, root=SYSFS, minimum=MINIMUM):
    """groups: CPUs per L3 cache (None: unknown); critical/compute: the two sides; split: whether the runtime separates them."""
    groups = cache_groups(allowed, root)
    if not groups or len(groups) < 2:
        return dict(groups=groups, critical=set(), compute=set(), split=False)
    critical = max(groups, key=len)   # the first of equally large ones
    compute = set().union(*groups)-critical
    return dict(groups=groups, critical=critical, compute=compute, split=min(len(critical), len(compute)) >= minimum)


def describe(cpus="", available=None, supported=None, root=SYSFS, usable=None):
    """One line for the settings screen: what was detected and what follows from it."""
    usable = os.sched_getaffinity(0) if usable is None else usable
    found = layout(parse_cpus(cpus) if cpus else usable, root)
    groups = found["groups"]
    prefix = "With this list: " if cpus else "Detected: "
    if not groups:
        return prefix+"the processor's cache layout could not be read. Linux decides where the game's threads run."
    if len(groups) == 1:
        return prefix+f"one processor cache group with {len(groups[0])} threads. No split is needed."
    sizes = [len(group) for group in groups]
    text = prefix+(f"{len(groups)} processor cache groups with {sizes[0]} threads each" if len(set(sizes)) == 1 else
                   f"{len(groups)} processor cache groups with {', '.join(map(str, sizes[:-1]))} and {sizes[-1]} threads")
    if not found["split"]:
        return text+f". They are too small to split (each side needs {MINIMUM}), so Linux decides where the game's threads run."
    if supported is not None and SWITCH not in supported and (available is None or SWITCH not in available):
        return text+". This AnyPS3 version does not split the game's threads between them yet."
    if available is not None and SWITCH not in available:
        return text+". Rebuild the game to let it split its threads between them."
    return text+": the game's time-critical threads and its computing threads are kept apart."
