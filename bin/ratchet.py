#!/usr/bin/env python3
"""A baseline that may only shrink. Generic: any counter you already have (complexity per function, broad excepts
per file, `noqa` per module) writes {"key": count} JSON; this compares it with a committed baseline.

  ratchet.py check  BASELINE CURRENT [--report-only]   fail if any count rose or a new key appeared with count > 0
  ratchet.py shrink BASELINE CURRENT                   rewrite BASELINE from CURRENT; refuses if anything rose

Exit: 0 ok, 1 a count rose (with --report-only it prints the rises and exits 0), 2 bad input, usage, or file error.
Soft first: start with `check --report-only` in CI, then drop the flag once the baseline is committed and the
numbers are stable. A deliberate rise is made by hand-editing the baseline in a PR that lists the key and number.
Counts are non-negative integers; a count of 0 is dropped from the baseline, so a fixed key can't come back free.
Concurrent shrink commands share a hidden lock file beside the baseline. Keep it in place while writers may run."""
import json
import os
import stat
import sys
import tempfile


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def unique_counts(pairs):
    counts = {}
    for key, value in pairs:
        if key in counts:
            raise ValueError(f"duplicate key {key!r}")
        counts[key] = value
    return counts


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, object_pairs_hook=unique_counts)
    except (OSError, ValueError) as e:
        die(f"ratchet: cannot read {path}: {e}")
    if not isinstance(data, dict):
        die(f"ratchet: {path}: expected a JSON object of key -> count")
    for k, v in data.items():
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            die(f"ratchet: {path}: {k!r}: count must be a non-negative integer, got {v!r}")
    return data


def compare(baseline, current):
    """Return (rises, drops) as lists of (key, before, after)."""
    rises, drops = [], []
    for k in sorted(set(baseline) | set(current)):
        before, after = baseline.get(k, 0), current.get(k, 0)
        if after > before:
            rises.append((k, before, after))
        elif after < before:
            drops.append((k, before, after))
    return rises, drops


def show(label, rows):
    for k, before, after in rows:
        print(f"  {label} {k}: {before} -> {after}")


def write_baseline(path, counts):
    mode = stat.S_IMODE(os.stat(path).st_mode)
    with tempfile.TemporaryDirectory(prefix=".ratchet-", dir=os.path.dirname(path)) as directory:
        staged = os.path.join(directory, "baseline.json")
        with open(staged, "w", encoding="utf-8") as f:
            json.dump(counts, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(staged, mode)
        os.replace(staged, path)


def compare_and_update(cmd, base_path, current, report_only):
    baseline = load(base_path)
    rises, drops = compare(baseline, current)
    if rises:
        print(f"ratchet: {len(rises)} count(s) rose")
        show("UP", rises)
    show("down", drops)
    if cmd == "check":
        if rises and not report_only:
            return 1
        print("ratchet: ok" if not rises else "ratchet: report only, not failing")
        return 0
    if rises:
        print("ratchet: refusing to rewrite the baseline while a count is up")
        return 1
    kept = {k: v for k, v in sorted(current.items()) if v > 0}
    try:
        write_baseline(base_path, kept)
    except OSError as e:
        die(f"ratchet: cannot write {base_path}: {e}")
    print(f"ratchet: baseline now has {len(kept)} key(s)")
    return 0


def main(argv):
    report_only = "--report-only" in argv
    args = [a for a in argv if a != "--report-only"]
    if len(args) != 3 or args[0] not in ("check", "shrink") or (report_only and args[0] != "check"):
        die(__doc__)
    cmd, base_path, cur_path = args
    current = load(cur_path)
    if cmd == "check":
        return compare_and_update(cmd, base_path, current, report_only)

    base_path = os.path.realpath(base_path)
    directory, name = os.path.split(base_path)
    # Keep the lock file so all writers lock the same inode even after replacing the baseline.
    try:
        with open(os.path.join(directory, f".{name}.ratchet-lock"), "a+b") as lock:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            return compare_and_update(cmd, base_path, current, report_only)
    except OSError as e:
        die(f"ratchet: cannot lock {base_path}: {e}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
