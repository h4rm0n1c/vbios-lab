"""vbios-lab: comparative structural research on NVIDIA VBIOS images.

    python3 -m vbioslab inventory OUT.json FILE_OR_DIR [...]     per-image structural record
    python3 -m vbioslab population INVENTORY.json OUTDIR         roms/tables/decoded/distributions.tsv, variants.png
    python3 -m vbioslab pairwise INVENTORY.json SHA_A SHA_B      two images: raw tables and decoded fields
    python3 -m vbioslab profile FILE [--json OUT]               board profile of one file, with evidence
    python3 -m vbioslab envytools INVENTORY.json ENVY_DIR OUT.tsv  board structure from nvbios output
    python3 -m vbioslab synth OUT.rom                            write the synthetic test image
"""
import os, runpy, sys
HERE = os.path.dirname(os.path.abspath(__file__))
COMMANDS = {"inventory": "inventory.py", "population": "population.py", "pairwise": "pairwise.py", "profile": "profile.py",
            "envytools": "envytools_adapter.py", "synth": "synth.py"}

def main():
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__); return 2
    script = os.path.join(HERE, COMMANDS[sys.argv[1]])
    sys.argv = [script] + sys.argv[2:]
    sys.path.insert(0, HERE)
    runpy.run_path(script, run_name="__main__")
    return 0

if __name__ == "__main__":
    sys.exit(main())
