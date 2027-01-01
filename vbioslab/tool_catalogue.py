"""Closed catalogue of MCP tools: what each tool does to its environment, how to narrow its reply, and a description
for every input. mcp_server.py merges it into tools/list; tests/test_rec_structure.py fails when a registered tool or
input is missing here, or an entry names a tool or input that no longer exists.

PAGING names the tools' own paging inputs, which reply_too_large offers before the generic reply_part route.

Effects (MCP annotations follow from them):
    read         reads files and configured inputs only (readOnlyHint: true)
    cache_write  writes a cache (under ~/.cache/vbios-lab or the temp directory) or temporary files
    subprocess   starts another program (git, envytools, cargo, Unicorn Python, rg, ...)
    build        may compile a configured tool in place on first use
    network      contacts a remote service (openWorldHint: true)
A description already present in a tool's own input schema wins over the one here.
"""

READ = ("read",)
IMAGE = "VBIOS image: a file path, or a SHA-256 prefix (at least 8 hex digits) of an image in the corpus index."
STOCK_TAGS = ("Chip tags, by name or 0x tag number; default all: GM107 GM108 GM200 GM204 GM206 GP100 GP102 GP104 "
              "GP106 GP107 GP108 GV100.")
WHERE = ("Select conditions, each one string: field=value, 'field in A,B', has:SECTION, version:SECTION>=N "
         "(e.g. generation=Pascal, has:memory).")
LINES = "Lines returned, 1 to 500 (default 200)."
CONFLICTS = "Include images with an identity conflict (default false: they are excluded and counted)."


def _p(**params):
    return params


CATALOGUE = {
    "vbios_pairwise": {"effects": READ, "narrow": None, "params": _p(
        image_a="First image: path or SHA-256 prefix of an indexed image.",
        image_b="Second image: path or SHA-256 prefix of an indexed image.")},
    "vbios_coverage": {"effects": READ, "narrow": None, "params": _p(include_identity_conflicts=CONFLICTS)},
    "vbios_initregs": {"effects": READ,
                       "narrow": "filter by role, register, block or kind; lower limit and page with offset/next_offset",
                       "params": _p(
        image=IMAGE,
        role="Keep records with exactly this role as it appears in records (e.g. write, masked write, read for condition).",
        register="Keep records for this register address (integer or hex string).",
        block="Keep records whose register is in this 4 KiB block (address & ~0xfff).",
        kind="Keep records of this kind: main, called or condition_table.",
        limit="Records per page, 1 to 200 (default 25); matched counts them all.",
        offset="Index of the first record of the page (default 0); use next_offset from the previous page.",
        format="json (default) or tsv.")},
    "vbios_objvbios": {"effects": READ, "narrow": None, "params": _p(
        query="OBJVBIOS offset (e.g. 0x3f4), stock getter (e.g. _nv060038rm) or vbios-lab field name.",
        image="Optional image (path or SHA-256 prefix): adds the value stock would hold for it.")},
    "stock_fields": {"effects": READ, "narrow": "give object, offset or chip", "params": _p(
        object="Exact stock object class name (e.g. OBJVBIOS).",
        offset="Byte offset in the object (integer or hex string).",
        chip="Keep rows that apply to this chip (e.g. GP104).")},
    "stock_hal": {"effects": ("subprocess", "cache_write"),
                  "effects_note": "runs the configured Unicorn Python; writes the stock HAL bind cache",
                  "narrow": "use slot, diff=[tagA, tagB], or fields with compact=true; give fewer tags",
                  "params": _p(
        object="Recorded class or seed object to bind (e.g. ClockManager). One of object, binder or function is required.",
        binder="Stock binder function to run directly; not with object.",
        tags=STOCK_TAGS,
        slot="One slot (byte offset in the object, integer or hex) to report per chip; not_found carries the scope searched.",
        function="Reverse search: stock function name or alias; returns cached bindings of it and names uncached objects.",
        form="Binder call form; must agree with a verified row when one exists.",
        on_class="Class the binder must be recorded for; a binder of another class is refused.",
        compact="With fields: return only the field results (default false).",
        fields="Offsets (integers/hex strings) or {offset, width} objects whose bytes the binders wrote.",
        diff="Exactly two chip tags to compare slot by slot.",
        run_missing="With function: run the binders of objects/chips not yet cached so the answer is complete (about 2 s per object; can take minutes). Default false: the reply reports partial coverage instead.")},
    "stock_control": {"effects": ("subprocess", "cache_write"),
                      "effects_note": "runs nvdriver's decode_rmapi_tables.py with the Unicorn Python and caches the "
                                      "table; dossier runs rg over nvdriver_src",
                      "narrow": None, "params": _p(
        query="RM control id (integer or hex), handler symbol (handler:NAME) or owner class.",
        dossier="Add nvdriver source files, cached open PRs and GitHub cache age (default false).")},
    "nv_register": {"effects": ("subprocess", "cache_write"),
                    "effects_note": "runs envytools lookup and git in the nvdriver checkout; stock_static reads the "
                                    "prepared stock callsite index (python3 -m vbioslab callsites-prepare builds it)",
                    "narrow": "fewer addresses; a smaller sources subset; query=first_read; a lower nvdriver_limit",
                    "params": _p(
        address="One register address (integer or hex string). Give address or addresses.",
        addresses="Up to 256 register addresses.",
        chip="Chip name, e.g. GP104 or GV100 (or give image).",
        image="Image whose inferred chip to use instead of chip: path or SHA-256 prefix.",
        value="Register value to decode into rnndb fields.",
        trace="Name of a configured stock BAR0 trace (default: the chip's traces).",
        query="all (default), first_read, or all_access (ordered accesses).",
        sources="Subset of name, nvdriver, traces, stock_static (default name, nvdriver, traces; stock_static is opt-in).",
        include_tools_tests="Also search nvdriver tools/ and tests/ (default false).",
        nvdriver_offset="First nvdriver reference line per address (default 0); use the nvdriver next_offset. Also pages nvdriver_semantic candidates and ambiguous rows (its own next_offset).",
        nvdriver_limit="nvdriver reference lines per address, 1 to 1000 (default 40); the same page size for nvdriver_semantic candidates and ambiguous rows.",
        format="json (default) or tsv (one row per register and trace).")},
    "vbios_initregs_vs_trace": {"effects": ("subprocess",),
                                "effects_note": "reads trace files with git in the nvdriver checkout",
                                "narrow": "use the tool's paging or filters", "params": _p(
        image=IMAGE,
        chip="Chip of the trace, e.g. GM107 or GP104.",
        trace="Name of a configured trace (default: the chip's trace).",
        format="json (default) or tsv.",
        offset="First comparison row of the page (default 0); use the reply's next_offset.",
        limit="Comparison rows per page, 1 to 500 (default 25).")},
    "vbios_find": {"effects": READ, "narrow": "lower limit or add filters", "params": _p(
        text="Text in the path, board name or BIOS version (case-insensitive).",
        device="PCI device id text (hex, e.g. 1b80).",
        chip="Inferred chip, e.g. GP104.",
        generation="Inferred generation, e.g. Pascal.",
        bios_version="Text in the BIOS version string.",
        limit="Images returned (default 25); counts cover all matches.",
        identity_conflict="true: only images with an identity conflict; false: none; unset: both.")},
    "vbios_profile": {"effects": READ,
                      "narrow": "path returns one subtree (e.g. memory_tables.clock); ask for fewer sections",
                      "params": _p(
        image=IMAGE,
        sections="Section names to return in full; call without sections for the list of names and their status.",
        strap="Memory strap index selecting memory configurations.",
        row="Memory Information entry index, for boards with selection mode 4: GP100 0x10e5c0 & 31, GV100 (0x205e4 >> 2) & 31.",
        path="Dotted path with [n] indexes for one subtree, e.g. memory_tables.clock or containers.images[2].")},
    "nvrs_vbios": {"effects": ("subprocess", "cache_write", "build"),
                   "effects_note": "builds nvdriver's Rust transforms with cargo into a cache, runs them and writes "
                                   "temporary ROM files",
                   "narrow": "fewer commands", "params": _p(
        image=IMAGE,
        commands="Transforms to run: devinit, rom, pmu-groups, volt-devices, thermal-table.")},
    "nvrs_diff": {"effects": ("subprocess", "cache_write", "build"),
                  "effects_note": "as nvrs_vbios, over every selected corpus image (slow)",
                  "narrow": "chip is the finest selection (a per-chip reply can still exceed the budget)", "params": _p(
        chip="Chip family to compare, e.g. GP104 (required over MCP; the whole corpus is a command-line run named in the refusal).",
        include_identity_conflicts=CONFLICTS)},
    "vbios_locate": {"effects": READ, "narrow": None, "params": _p(
        image=IMAGE,
        offset="Address to translate (integer or hex string).",
        space="Coordinates of offset: pointer (value stored in the ROM, default), image or file.")},
    "vbios_memprog": {"effects": READ, "narrow": None, "params": _p(
        image=IMAGE, strap="Strap value read on the board (0..31).")},
    "vbios_board_power": {"effects": READ, "narrow": None, "params": _p(
        image=IMAGE,
        readings="{\"SENSOR.INPUT\": mW} or {\"SENSOR.INPUT\": {\"mw\": N, \"ma\": N, \"mv\": N}}; the names are in inputs.",
        pstate="P0 to P15, for estimates per P-state.")},
    "vbios_power_counter": {"effects": READ, "narrow": None, "params": _p(
        image=IMAGE,
        mv="Core voltage in mV, 300..2000.",
        temperature_c="GPU temperature in degrees C, -40..150.",
        leakage_ma="Leakage current of the chip in mA (IDDQ). A value of one chip: the reply does not repeat it.",
        fuses="Instead of leakage_ma: raw values of the fuse fields {VBIOS field id: value}; without them the reply names the fields.")},
    "vbios_vf_curve": {"effects": READ,
                       "narrow": "ask for one mhz, mv or clocks instead of the short curve", "params": _p(
        image=IMAGE,
        mhz="GPC domain clock to reach, in the image's units (Pascal GPC2CLK is twice the GPC clock).",
        mv="Rail voltage in mV: report the clocks at the highest 6.25 mV step not above it (Pascal: of the 10 mV curve point at or below that step).",
        clocks="Object {domain name: MHz}, any clocks, each domain independent; e.g. {\"GPCCLK\": 1530, \"XBARCLK\": 1400}.",
        fuses="Object {VFE fuse id: value} read from the card (value in VFE units, e.g. {\"7\": 1949}); unread ones give a range. "
              "Kepler and Maxwell: {\"speedo\": N}.",
        temperature_c="Temperature for every VFE temperature channel, 0..105; omitted gives a range.",
        pairs="Measured [mV, MHz] or [mV, MHz, domain] rows from this card, used to fit the one unread fuse.",
        pair_kind="curve_point: MHz is the V/F curve value at mV (default); lowest_voltage_for: mV is the lowest step that reaches MHz.",
        slave_rule="ratio_before_rounding or ratio_after_rounding for ratio (fabric) domains; default: the chip's own (GV100 before, Pascal after).",
        rail="Voltage rail of a Pascal board with two rails: 0 (default) or 1.",
        pstate="Kepler and Maxwell: P-state id whose clock steps are used; 15 is P0 (default).")},
    "vbios_read": {"effects": READ, "narrow": None, "params": _p(
        image=IMAGE,
        offset="Start address (integer or hex string).",
        length="Bytes to read, 1..256 (default 64).",
        space="Coordinates of offset: pointer, image (default) or file.")},
    "vbios_census": {"effects": READ, "narrow": "lower limit or group by fewer fields", "params": _p(
        where=WHERE,
        group_by="Fields to group by, e.g. chip, file_kind, bit.P.version, pstate40_selector.",
        limit="Groups returned (default 40); more_groups counts the rest.")},
    "stock_address": {"effects": ("cache_write",),
                      "effects_note": "caches the stock symbol map; loads nvdriver's ELF parser code",
                      "narrow": None, "params": _p(
        address="Ghidra address of the stock object (hex string). Give address, or section with offset.",
        section="ELF section name, e.g. .text or .rodata.",
        offset="Offset in section (hex string).")},
    "vbios_select": {"effects": READ, "narrow": "lower limit or add conditions", "params": _p(
        where=WHERE,
        limit="Images returned (default 50); counts cover all matches.")},
    "vbios_cite": {"effects": READ, "narrow": "give keys", "params": _p(
        keys="Evidence keys (the evidence lists in profile output); none lists all keys.")},
    "stock_callsites": {"effects": ("cache_write", "subprocess"),
                        "effects_note": "reads the prepared stock callsite index and never builds it (python3 -m "
                                        "vbioslab callsites-prepare does); function reads the stock_hal bind cache; "
                                        "object runs stock_hal, which writes that cache",
                        "narrow": "caller= (the sites inside one function) or slot= (one displacement) asks a narrower question; with caller= or slot=, omit object", "params": _p(
        slot="HAL slot displacement (hex string). Give exactly one of slot, function, caller.",
        function="Stock function bound in a HAL slot: sites at its bound displacements in three groups (proven, slot candidates, ownership conflict); only proven is attribution; direct calls not indexed.",
        caller="Stock function containing the call sites (its own indirect calls, not its callers).",
        object="Class whose per-chip bindings to add to each site.")},
    "stock_field_writers": {"effects": READ,
                            "effects_note": "reads the prepared stock callsite index (python3 -m vbioslab "
                                            "callsites-prepare builds it)",
                            "narrow": "give width, caller or address", "params": _p(
        offset="Object byte offset the store must overlap (hex string).",
        width="Keep stores of exactly this many bytes.",
        caller="Keep stores in this stock function.",
        address="Keep the store at this instruction address (hex string).",
        limit="Writer rows per page, 1 to 1000 (default 100).",
        page="Paging object {limit, offset}: offset is the row offset (named page because offset is the object byte offset); the reply's page.next_offset gives the next page")},
    "stock_register_refs": {"effects": READ,
                            "effects_note": "reads the prepared stock callsite index (python3 -m vbioslab "
                                            "callsites-prepare builds it)",
                            "narrow": None, "params": _p(
        address="Register address (hex string).")},
    "evidence_lookup": {"effects": ("subprocess", "cache_write"),
                        "effects_note": "runs git in the configured repositories and caches the evidence index",
                        "narrow": "lower limit or page with offset", "params": _p(
        query="Symbol, address, OBJVBIOS offset, RM control, class, table or BIT name, issue/PR number, or any "
              "text of at least 3 characters (case-insensitive, every line of every source).",
        limit="Results per source, 1 to 200 (default 20).",
        offset="Per-source result offset for paging; each source reports next_offset (default 0).")},
    "evidence_refresh": {"effects": ("network", "subprocess", "cache_write"),
                         "effects_note": "read-only gh api GET calls to GitHub; rewrites the GitHub cache",
                         "narrow": None, "params": _p(
        repo="GitHub repository owner/name (default: the configured github_repo).")},
    "fw_list": {"effects": ("subprocess", "cache_write", "build"),
                "effects_note": "stock: runs nvdriver's firmware extractor into a temp cache; vbios: runs the "
                                "nvdriver Rust bridge (cargo build on first use)",
                "narrow": "give chip or image", "params": _p(
        source="stock (default: packed stock firmware or checked-in GSP payloads) or vbios (BIT 'p' Falcon images).",
        chip="With source=stock: GV100, GP104, TU102, TU116, GA100 or GA102.",
        image="With source=vbios: " + IMAGE)},
    "fw_info": {"effects": ("subprocess", "cache_write", "build"),
                "effects_note": "as fw_list", "narrow": "give ucode", "params": _p(
        source="stock (default) or vbios.",
        image="stock: descriptor hex or name from fw_list; vbios: " + IMAGE,
        chip="With source=stock: GV100, GP104, TU102, TU116, GA100 or GA102.",
        ucode="With source=vbios: one table row: index:N, app:N, an application id or name, or a descriptor pointer.")},
    "fw_disasm": {"effects": ("subprocess", "cache_write", "build"),
                  "effects_note": "runs envydis or LLVM objdump; builds envydis with cmake in the configured envytools "
                                  "tree when missing; stock source extracts firmware into a temp cache",
                  "narrow": None, "params": _p(
        source="vbios (default) or stock.",
        image="stock: descriptor hex or name from fw_list; vbios: " + IMAGE,
        chip="With source=stock: GV100, GP104, TU102, TU116, GA100 or GA102.",
        offset="Start, relative to the image payload, or an IMEM address with space=imem (default 0).",
        space="Space of offset: payload (default) or imem.",
        length="Bytes to disassemble, at most 512 (default 64).")},
    "fw_vbios_ucodes": {"effects": ("subprocess", "cache_write", "build"),
                        "effects_note": "image: runs the nvdriver Rust bridge (cargo build on first use)",
                        "narrow": "page with offset/next_offset or lower limit", "params": _p(
        image=IMAGE + " Give image or census.",
        census="Count app ids and distinct payloads by family over the corpus instead (default false).",
        include_identity_conflicts="With census: " + CONFLICTS,
        offset="First table row of the page (default 0); use page.next_offset.",
        limit="Table rows per page, 1 to 64 (default 20).")},
    "fw_layout": {"effects": ("subprocess", "cache_write"),
                  "effects_note": "stock: runs nvdriver's firmware extractor into a temp cache; split: reads descriptor_file",
                  "narrow": None, "params": _p(
        source="stock (default: a packed stock record) or split (a linux-firmware split descriptor file).",
        chip="With source=stock: the stock chip, e.g. GP104 or GV100.",
        image="With source=stock: descriptor hex or name from fw_list.",
        descriptor="With source=stock: descriptor hex or name from fw_list (alternative to image).",
        layout="Descriptor layout: auto (default; picks one only when exactly one matches the record structure, else errors), legacy, v1 or v2.",
        descriptor_file="With source=split: path of the split descriptor to decode.")},
    "fw_index": {"effects": ("subprocess", "cache_write", "build"),
                 "effects_note": "extracts stock firmware and runs envydis; caches the index in the temp directory",
                 "narrow": "fw_xref answers one address or DMEM range from the same index", "params": _p(
        chip="Stock chip as in fw_list: GV100, GP104, TU102, TU116, GA100 or GA102.",
        image="Stock firmware id, name or descriptor from fw_list.",
        isa="fuc5 or fuc6 (GP104 defaults to fuc5).")},
    "fw_xref": {"effects": ("subprocess", "cache_write", "build"),
                "effects_note": "as fw_index", "narrow": "a smaller start/end range", "params": _p(
        chip="Stock chip, as in fw_index.",
        image="Stock firmware descriptor hex or name, as in fw_index.",
        address="Code address or DMEM byte address (hex) to find references to. Give address, or start and end.",
        space="Space of a code address: payload (default) or imem.",
        start="First DMEM byte address of the range (inclusive).",
        end="End DMEM byte address of the range (exclusive).",
        register="PMU images: a BAR0 register or port (0x020330, 0x10b330 or 0x1330) to find the code that reads or writes it. "
                 "Give register alone.",
        isa="fuc5 or fuc6, as in fw_index.")},
    "nvgpu_hw": {"effects": READ, "narrow": "lower limit, or give chip or unit", "params": _p(
        name="Macro name text (case-insensitive substring). Give one of name, address, value.",
        address="Register address (hex string).",
        value="Numeric value of a field or enum-like constant (hex string).",
        chip="Keep matches from this chip's header directory (as named in results).",
        unit="Keep matches from this unit (header name without hw_ and _<chip>.h).",
        limit="Matches returned (default 100).")},
    "nv_names_check": {"effects": READ, "effects_note": "reads the given source paths",
                       "narrow": "fewer paths or chips", "params": _p(
        paths="Rust or C source files or directories to check.",
        chips="Compare only with these chips' headers (default all configured).")},
    "stock_nvoc_class": {"effects": READ, "narrow": None, "params": _p(
        class_id="Class id (integer or hex), class name, or GPU+0xOFFSET for the class at a GPU child offset.")},
    "stock_gpu_children": {"effects": ("subprocess", "cache_write"),
                           "effects_note": "executes stock code in Unicorn in a worker process for chips not cached",
                           "narrow": "fewer tags or page with offset/limit", "params": _p(tags=STOCK_TAGS,
        offset="Row offset for paging over (tag, child) rows (default 0).",
        limit="Rows per page, 1 to 1000 (default 100).")},
    "stock_gpu_hal_slot": {"effects": ("subprocess", "cache_write"),
                           "effects_note": "executes stock code in Unicorn in a worker process for chips not cached",
                           "narrow": "fewer tags", "params": _p(
        slot="8-byte-aligned byte offset in the GPU object (integer or hex), e.g. 0x2e0.",
        tags=STOCK_TAGS)},
    "stock_nvoc_vtable_slot": {"effects": READ, "narrow": None, "params": _p(
        class_id="Class id (integer or hex) or class name.",
        slot="Byte offset of the engine-stage method slot (integer or hex).")},
    "fw_program_census": {"effects": ("subprocess", "cache_write", "build"),
                          "effects_note": "disassembles every program with envydis on a cold cache; writes the census "
                                          "cache",
                          "narrow": "choose a view; page with limit and offset", "params": _p(
        view="programs, families, family, program, sites, decode_failures or source_errors; none gives the overview.",
        program_id="Program id (or unique prefix) for view=program.",
        family="Family id for view=family, or a filter for programs/sites.",
        section="With view=program: provenance, segmentation_fields, opcode_histogram, unnamed_sites, io_accesses, "
                "high_address_accesses, unresolved_data_accesses or read_derived_data_accesses.",
        opcode_form="Filter: opcode form as named in opcode_histogram.",
        io_register="Filter: I/O register address (integer or hex).",
        high_part="Filter: high address part (integer or hex).",
        engine="Filter: Falcon engine name.",
        chip="Filter: chip name.",
        limit="Rows per page (default 25). A page also stops at a fixed 24 KiB (budget_shortened, page.next_offset); "
              "max_reply_bytes does not raise that.",
        offset="First row of the page (default 0); use page.next_offset.",
        sources="Census sources: subset of vbios, stock, firmware (default all three).",
        index_path="Corpus index to use instead of the configured one.",
        chips="Stock chips to include (default GP104, GV100, TU102, TU116, GA100, GA102).",
        firmware_root="Firmware directory to use instead of the configured one.")},
    "driver_model": {"effects": ("subprocess", "cache_write"), "effects_note": "the first question unpacks the model (200 MB) into the cache",
                     "narrow": "lower limit, a smaller depth, or relations", "params": _p(
        item="Id, or a part of an id or name that only one item has.",
        view="show (default), effects, causes or path.",
        to="With view=path: the other item.",
        depth="With effects or causes: links to follow, 1 to 6 (default 2).",
        relations="Keep these relations only, e.g. writes, reads, calls, uses.",
        chip="Keep links that hold for this chip, e.g. GM107.",
        proven="Leave out inference, grade I (default false).",
        limit=LINES)},
    "vbios_explain": {"effects": ("subprocess", "cache_write"), "effects_note": "unpacks the model as driver_model does",
                      "narrow": "lower limit", "params": _p(
        what="ROM offset, rom:0x.., reg:0x.., field id, or stock function (_nv000300rm).",
        limit=LINES)},
    "stock_run": {"effects": ("subprocess", "cache_write"), "effects_note": "runs stock code in Unicorn; keeps the built world in ~/.cache/nvx",
                  "narrow": "lower limit", "params": _p(
        function="Stock symbol or RM control id.",
        args="gpu, a child object (Pmu, OBJCE.1), a number, buf, buf:SIZE, buf=1,0x20:8, NAME+0x68 or *NAME+0x68. Default: gpu and the object whose method it is. A control takes one buffer.",
        chip="World: GM107 (default) or GV100.",
        mode="run (default) or vector.",
        before="Calls to make first in the same world, each 'SYMBOL ARG...'.",
        change="{register: value}: other values for a run that is compared with the plain one.",
        stage="How far stock's own start runs first: attach, preinit, init or load (default).",
        rom="VBIOS file of another GM107 card, on the registers of the recorded card. The reply is labelled MIXED.",
        assume="{register: value} for registers that the trace does not have.",
        limit=LINES)},
    "pmu_handler": {"effects": ("subprocess", "cache_write"), "narrow": "lower limit", "params": _p(
        what="view=request: UNIT/FUNCTION in hex (0d/00). view=facts: IMAGE:0xADDRESS (pmu.gp102.0x114f698:0x138).",
        view="request (default) or facts.",
        request="Request bytes in hex (default zeros).",
        set_bytes="Request fields, each OFFSET.WIDTH=VALUE.",
        explore="Also try the values around each constant that a request byte is compared with (default false).",
        limit=LINES)},
    "research_job": {"effects": ("subprocess", "cache_write", "build"),
                     "effects_note": "builds and runs the code of the given tree; results in ~/.cache/vbios-lab/jobs for 14 days",
                     "narrow": "lower limit", "params": _p(
        action="start, status, stop or list.",
        job="Job id, for status and stop; also of a job that another tool gave.",
        kind="With start: what to do.",
        tree="Absolute path of an nvdriver clone (compare_* and replay_requests). It is not written.",
        chip="compare_controls: GM107 (default), GP102. replay_requests: also GV100.",
        ref="compare_graphics: commit (default HEAD). replay_requests: commit to compare with.",
        harness="compare_graphics: gm107-golden, gm107-645 or gp106.",
        firmware="compare_graphics: firmware file for GM107 (nvx/README.md).",
        offset="First line of the output (default 0); use next_offset.",
        limit=LINES)},
}

# The tool's own paging inputs (row offset and page size), offered by reply_too_large before reply_part. A tool's
# other "offset" or "limit" inputs (an object offset, an address, a result cap) are not paging.
PAGING = {"vbios_initregs": ("offset", "limit"), "vbios_initregs_vs_trace": ("offset", "limit"),
          "stock_gpu_children": ("offset", "limit"), "evidence_lookup": ("offset", "limit"),
          "fw_program_census": ("offset", "limit"), "stock_field_writers": ("page", "limit"),
          "fw_vbios_ucodes": ("offset", "limit"), "research_job": ("offset", "limit"), "nv_register": ("nvdriver_offset", "nvdriver_limit")}

BUDGET_PARAM = "max_reply_bytes"
BUDGET_DESCRIPTION = "Reply byte limit (default %d, max %d)."
# Server arguments on every tool, removed before the tool runs (mcp_server._call_tool); no tool may take them itself.
# reply_part's schema is retrieval.SCHEMA (PART_SCHEMA at the end), so its description lives with the code serving it.
PART_PARAM = "reply_part"


def entry(name):
    """The catalogue entry for a tool, or None when the tool is not classified."""
    return CATALOGUE.get(name)


def annotations(name):
    """MCP tool annotations from the declared effects. An unclassified tool claims nothing."""
    e = entry(name)
    if e is None:
        return {"readOnlyHint": False}
    effects = set(e["effects"])
    read_only = effects == {"read"}
    out = {"readOnlyHint": read_only, "openWorldHint": "network" in effects}
    if not read_only:
        out["destructiveHint"] = False   # caches and builds are additive; nothing the caller owns is changed
        out["idempotentHint"] = "network" not in effects
    return out


def effects_text(name):
    """The sentence appended to a tool's description."""
    e = entry(name)
    if e is None:
        return "Effects: not classified."
    labels = {"read": "pure read", "cache_write": "cache write", "subprocess": "subprocess",
              "build": "builds a tool on first use", "network": "network"}
    text = "Effects: " + ", ".join(labels[x] for x in e["effects"])
    return text + (" (%s)." % e["effects_note"] if e.get("effects_note") else ".")


def schema(name, props, required, default_budget, max_budget):
    """The advertised input schema: each property with its description, plus the per-call budget argument."""
    params = (entry(name) or {}).get("params", {})
    out = {}
    for key, spec in props.items():
        spec = dict(spec)
        if "description" not in spec and key in params:
            spec["description"] = params[key]
        out[key] = spec
    out[BUDGET_PARAM] = {"type": "integer", "description": BUDGET_DESCRIPTION % (default_budget, max_budget)}
    out[PART_PARAM] = dict(PART_SCHEMA)
    return {"type": "object", "properties": out, "required": list(required)}


def audit(tools):
    """Problems that make the catalogue disagree with the registered tools (empty when closed and complete)."""
    problems = []
    for name, (_fn, _desc, props, _req) in tools.items():
        e = entry(name)
        if e is None:
            problems.append("tool %s is not in tool_catalogue.CATALOGUE" % name)
            continue
        bad = set(e["effects"]) - {"read", "cache_write", "subprocess", "build", "network"}
        if bad or not e["effects"] or ("read" in e["effects"] and len(e["effects"]) > 1):
            problems.append("tool %s has invalid effects %r" % (name, e["effects"]))
        for key, spec in props.items():
            if not spec.get("description") and not e["params"].get(key):
                problems.append("input %s.%s has no description" % (name, key))
        for key in set(e["params"]) - set(props):
            problems.append("catalogue describes %s.%s, which the tool does not take" % (name, key))
        for key in PAGING.get(name, ()):
            if key not in props:
                problems.append("tool %s pages with %s, which it does not take" % (name, key))
        for reserved in (BUDGET_PARAM, PART_PARAM):
            if reserved in props:
                problems.append("tool %s takes %s itself; the server reserves it" % (name, reserved))
    for name in set(PAGING) - set(tools):
        problems.append("PAGING lists %s, which is not registered" % name)
    for name in set(CATALOGUE) - set(tools):
        problems.append("catalogue lists %s, which is not registered" % name)
    return problems


def _part_schema():
    import retrieval
    assert retrieval.PARAM == PART_PARAM
    return retrieval.SCHEMA


PART_SCHEMA = _part_schema()
