"""Look for the real identity of the board in what a recording session hands out. Prints counts only, never the identity.

    python3 -I idcheck.py RAW-FOLDER OUT-FOLDER

RAW-FOLDER holds "identity" (one line, "SERIAL, UUID", as nvidia-smi prints them) and the unmasked files. Each form of the two (mask.forms) is looked for in every
file of both folders: in the text of the file, and in the bytes that the hexadecimal strings of a recording stand for. The raw files must show each of the two at
least once: a check that finds nothing there proves nothing. A file of OUT-FOLDER that holds one is deleted, exit 1.
A monitor likewise: what the raw files show of one (monitor.py), and RAW-FOLDER/monitor (what mask.py learned in this session), is looked for in OUT-FOLDER,
and so is an EDID with anything left behind its first 8 bytes; the driver's own virtual monitor, in the reply that carries it, is not a monitor.
"""
import json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mask  # noqa: E402

HEX = re.compile(rb'"([0-9a-f]{8,})"')


def places(path, needles):
    """{(what, form): count} in one file."""
    data, found = path.read_bytes(), {}
    parts = [data] + [bytes.fromhex(m[1].decode()) for m in HEX.finditer(data) if len(m[1]) % 2 == 0]
    low = [data.lower()] if path.suffix != ".jsonl" else []
    for needle, key in needles.items():
        n = sum(p.count(needle) for p in parts) + sum(p.count(needle.lower()) for p in low if needle.lower() != needle)
        if n:
            found[key] = found.get(key, 0) + n
    return found


def main():
    raw, out = map(Path, sys.argv[1:3])
    needles, wanted, bad = {}, [], 0
    for item in re.split(r"[,\n]", (raw / "identity").read_text()):
        if not item.strip():
            continue
        what = "uuid" if mask.TEXT_UUID.fullmatch(item.strip().encode()) else "serial"
        forms = mask.forms(item)
        if not forms:
            print(f"{what}: nvidia-smi gives none")
            bad |= what == "uuid"
            continue
        wanted.append(what)
        needles.update({k: (what, form) for k, form in forms.items()})
    total = {}
    for path in sorted(raw.iterdir()):
        if path.is_file() and path.name not in ("identity", "monitor"):
            for key, n in places(path, needles).items():
                total[key] = total.get(key, 0) + n
    for what in ("serial", "uuid"):
        shown = ", ".join(f"{form} {n}" for (w, form), n in sorted(total.items()) if w == what)
        print(f"raw files, {what}: {shown or 'not found'}")
        if what in wanted and not shown:
            print(f"the check of the {what} proves nothing")
            bad = 1
    items = mask.load_monitor(raw / "monitor")
    own = mask.monitors([p for p in sorted(raw.iterdir()) if p.is_file() and p.name not in ("identity", "monitor")], items)
    if items:
        print(f"monitor: {len(items)} forms of its identity looked for")
    files = [p for p in sorted(out.iterdir()) if p.is_file() and p.name != "idcheck.txt"]
    for path in files:
        found = places(path, needles)
        # pictures hold any three letters by chance: there only the long items count
        left = mask.monitor_left(path, {i for i in items if len(i[0]) >= 5} if path.suffix == ".h264" else items, own)
        if left:
            found["monitor", "identity"] = left
        if found:
            print(f"{path.name}: LEFT IN: " + ", ".join(f"{w} as {form} {n}" for (w, form), n in sorted(found.items())) + "; file deleted")
            path.unlink()
            bad = 1
    print(f"handed out: {len(files)} files looked at, " + ("NOT clean" if bad else "clean"))
    sys.exit(bad)


if __name__ == "__main__":
    main()
