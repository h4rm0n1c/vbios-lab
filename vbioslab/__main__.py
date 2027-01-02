"""vbios-lab: comparative structural research on NVIDIA VBIOS images.

    python3 -m vbioslab inventory OUT.json FILE_OR_DIR [...] [--files-from LIST] [--update]   per-image record
    python3 -m vbioslab population INVENTORY.json OUTDIR [--include-identity-conflicts] [--no-figure]   roms/tables/decoded/distributions.tsv, variants.png
    python3 -m vbioslab population INVENTORY.json --out DIR [--manifest TSV ...] [--study 1|2|3|4|5|all] [--include-identity-conflicts] [--no-figure]
                                                                the population studies of nvdriver #1530 to #1534
    python3 -m vbioslab pairwise INVENTORY.json SHA_A SHA_B      two images: raw tables and decoded fields
    python3 -m vbioslab profile FILE [--json OUT] [--voltage-eval SPEEDO:FUSE_VERSION:TEMPERATURE] [--strap N | --row N]
                                                                board profile of one file, with evidence
    python3 -m vbioslab compare FILE_A FILE_B [--json]          two boards: decoded settings and startup writes that differ
    python3 -m vbioslab unpack FILE [--out DIR]                 VBIOS images in an NVIDIA update program, also those stored as differences
    python3 -m vbioslab memprog FILE --strap N --mhz M [--json OUT]
                                                                memory switch register words for one strap and clock (GDDR5)
    python3 -m vbioslab memorder FILE --strap N --to MHZ [--from MHZ] [--regs JSON] [--trained] [--json OUT]
                                                                the whole memory switch script, step by step (Maxwell, Pascal; docs/memorder.md)
    python3 -m vbioslab board-power FILE [--reading SENSOR.INPUT=MW[,MA,MV] ...] [--pstate P0] [--json OUT]
    python3 -m vbioslab power-counter FILE --mv MV --temperature C (--leakage-ma MA | --fuse ID=VALUE ...) [--json OUT]
                                                                register words of the power counter in the GPU (Maxwell, Pascal)
    python3 -m vbioslab memseq list|show|state|diff|run SOURCE[#NAME] [...]
                                                                PMU memory scripts: read, label, compare, run offline (docs/memseq.md)
    python3 -m vbioslab envytools INVENTORY.json ENVY_DIR OUT.tsv  board structure from nvbios output
    python3 -m vbioslab synth OUT.rom [--full] [--nvgi] [--ccb41] [--pp30] [--pascal] [--power] [--kepler]
                                                                write a synthetic test image
    python3 -m vbioslab coverage INVENTORY.json [--manifest TSV ...] [--out DIR] [--include-identity-conflicts]   counts, duplicates, wrapper variants
    python3 -m vbioslab provenance INVENTORY.json --manifest TSV [...] [--all]   manifest consistency
    python3 -m vbioslab select INVENTORY.json CONDITION [...]   images by decoded fields (sha256, path)
    python3 -m vbioslab initscripts FILE_A [FILE_B]             init-script framing; two files: opcode-sequence comparison
    python3 -m vbioslab initregs FILE [--tsv]                   static init-script register operands and condition table
    python3 -m vbioslab register CHIP ADDRESS [VALUE]           register name, nvdriver references, stock BAR0 trace accesses
    python3 -m vbioslab regrefs ADDRESS...                       nvdriver references through constants and BASE + OFFSET
    python3 -m vbioslab objvbios OFFSET|FUNCTION|NAME [FILE]    stock OBJVBIOS field map; with FILE, the values stock holds
    python3 -m vbioslab nvrs-diff [--chip CHIP] [--out DIR] [--include-identity-conflicts]    compare nvdriver Rust transforms with vbios-lab decoders
    python3 -m vbioslab evidence QUERY... [--limit N]          nvdriver, research notes, vbios-lab, cached GitHub
    python3 -m vbioslab evidence-refresh [--repo OWNER/REPO]    refresh issues, PRs and comments via authenticated gh
    python3 -m vbioslab nvoc class ID|NAME | children [--tags CHIP ...] | slot OFFSET [--tags CHIP ...]
                                                                stock NVOC classes, GPU children and GPU HAL slots
    python3 -m vbioslab nvoc vtable CLASS_ID SLOT                  recorded class stage method from the GV100 spine
    python3 -m vbioslab program-census [--source vbios|stock|firmware] [--index INVENTORY.json] [--out CENSUS.json]
                                                                deduplicated Falcon code, reachability, families and sites
    python3 -m vbioslab pstate40-domains FILE [--interpretation r580-178.04|r470] [--json]
                                                                P-state 4.0 domain identity under the named driver rule
    python3 -m vbioslab falcon-call --chip CHIP --image DESCRIPTOR --call ADDR[,rN=VALUE...] [...]
                                                                run a stock PMU/SEC2 function offline [E]; --help
    python3 -m vbioslab callsites-prepare [--status]            build the stock callsite index and stock_hal bindings
                                                                that stock_callsites/field_writers/register_refs read
"""
import os, runpy, sys
HERE = os.path.dirname(os.path.abspath(__file__))
COMMANDS = {"inventory": "inventory.py", "population": "population.py", "pairwise": "pairwise.py", "profile": "profile.py",
            "envytools": "envytools_adapter.py", "synth": "synth.py", "coverage": "coverage.py", "provenance": "provenance.py",
            "select": "selection.py", "initscripts": "initscript.py", "initregs": "initscript.py", "register": "registers.py",
            "objvbios": "objvbios.py", "memprog": "memprog.py", "memorder": "memorder.py", "power-counter": "power_counter.py", "board-power": "board_power.py", "memseq": "memseq.py", "regrefs": "semantic.py", "nvrs-diff": "nvrs_diff.py",
    "nvoc": "nvoc.py", "regress": "regress.py", "program-census": "program_census.py",
    "pstate40-domains": "domain_identity.py", "falcon-call": "falcon_call.py",
    "unpack": "unpack.py", "compare": "compare.py"}

def main():
    if len(sys.argv) == 2 and sys.argv[1] in ("--help", "-h", "help"):
        print(__doc__)
        return 0
    if len(sys.argv) >= 2 and sys.argv[1] in ("evidence", "evidence-refresh", "evidence-rebuild"):
        sys.path.insert(0, HERE)
        import evidence_index
        command = sys.argv[1]
        args = sys.argv[2:]
        subcmd = {"evidence": "lookup", "evidence-refresh": "refresh", "evidence-rebuild": "rebuild"}[command]
        return evidence_index.main([subcmd] + args)
    if len(sys.argv) >= 2 and sys.argv[1] == "callsites-prepare":
        sys.path.insert(0, HERE)
        import tools_callsites
        return tools_callsites.main(sys.argv[2:])
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__); return 2
    if sys.argv[1] == "pstate40-domains" and len(sys.argv) == 3 and sys.argv[2] in ("--help", "-h"):
        print("usage: python3 -m vbioslab pstate40-domains FILE [--interpretation r580-178.04|r470] [--json]")
        return 0
    script = os.path.join(HERE, COMMANDS[sys.argv[1]])
    sys.argv = [script] + (["initregs"] if sys.argv[1] == "initregs" else []) + sys.argv[2:]
    sys.path.insert(0, HERE)
    runpy.run_path(script, run_name="__main__")
    return 0

def run():
    """Run main(). A missing file, an unconfigured source or a refused argument ends with one line naming it
    (exit 1); set VBIOSLAB_DEBUG=1 for the traceback."""
    try:
        return main()
    except (OSError, RuntimeError, ValueError) as exc:
        if os.environ.get("VBIOSLAB_DEBUG"):
            raise
        print("vbios-lab: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(run())
