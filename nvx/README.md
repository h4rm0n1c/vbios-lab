# nvx: research tools of vbios-lab

Tools to study NVIDIA's closed Linux driver **580.178.04** without a GPU. They run the driver's own code and its firmware offline, compare the result
with [nvdriver](https://github.com/nvdriver/nvdriver), and hold what was learned in one model. Chips: GM107, GP102 to GP108 and GV100.

**This is a working research tool, and it is still growing.** Issues, corrections and pull requests are welcome, most of all a result that you can show is wrong.
One person maintains it in their spare time, so answers can take a while. Licence: MIT (`LICENSE`). It is for research and interoperability.

The decoders in the folder above have stricter rules (see the [README](../README.md) of vbios-lab). Here a result has a grade, and the table "The tools" says what it cannot
prove. An agent can use the tools over MCP: `driver_model`, `vbios_explain`, `stock_run`, `pmu_handler`, `research_job` ([docs/mcp-tools.md](../docs/mcp-tools.md)).

No file of NVIDIA is here: no driver, no firmware, no VBIOS. You supply them, and `setup.sh` checks them. Nothing here opens a GPU, except the recorder in
`capture/`, which only watches a program that you start.

## Setup

Needs Linux on x86-64, Python 3.11 or later with `venv`, `git`, `cmake`, `make`, `gcc`, `flex`, `bison`, `pkg-config`, libxml2 headers, `xz`, and about 1.5 GB.
`nvx-replay`, `nvx-ctldiff` and `nvx-grcmp` also need `cargo` with the toolchain that nvdriver names.

You supply:

| File | What | SHA-256 |
|---|---|---|
| `nv-kernel.o_binary` | from the driver package 580.178.04 for x86-64: `sh NVIDIA-Linux-x86_64-580.178.04.run -x`, then `kernel/nvidia/nv-kernel.o_binary` | `5269a23ffba19a17fe16f076463e7ad4151254659441d1711bee6c6221ff6f4b` |
| GTX 750 Ti VBIOS | EVGA 3842-3751, 166,912 bytes. Only for the GM107 world of `nvx-exec` and what uses it, and for `nvx-vbios` | `6c9672475620452426d2bc538cc5a05cec39eb0e52b5e28bc0a7dd87d9ee1733` |
| Tesla V100 VBIOS, optional | V100-PCIE-32GB, 88.00.48.00.02. `nvx-replay --chip GV100` needs it, and `nvx-ctldiff` takes 9 minutes with it, else more than 30 (each run also starts a V100). After the setup: `deps/venv/bin/python3 make_v100_inputs.py deps/v100 FILE` | `df2063e981f49d8a65920599b2fd51c47cbf64d16a2da5397c5b25443c217d2d` |
| Tesla P40 trace, optional | the public trace v2 in nvdriver issue 530, as `deps/p40/trace.txt.gz`. Needed for Pascal (`nvx-exec --chip GP10x`). It lacks some fuses; `--chip GP10x` sets the two that the driver's start code needs, with `--trace` give `--assume 21c04=1 --assume 21434=1` | `93b2a9dcb365dcaf9ed91b310ed39d2eec70fbe25c57186946413b933fc9ed67` |
| Tesla P40 VBIOS, optional | 86.02.23.00.01, as `deps/p40/vbios.rom`: what `--chip GP102` takes without `--rom` | `e0a79d1f36572f7737a3a638ef292a00bbbd9fb3239f051156426290ed7bad4f` |

    cd nvx; ./setup.sh /path/to/nv-kernel.o_binary /path/to/gtx750ti.rom

It puts everything in `deps/`: nvdriver at `0ec167a0a3c1`, envytools at `f102b82381f3`,
NVIDIA's open kernel modules 580.178.04, and a Python environment with unicorn 2.1.4, capstone 5.0.6, pyelftools 0.32 and tree-sitter 0.25.2. `NVX_DEPS` names another folder.
Results of runs are kept in `~/.cache/nvx`.

## Three examples

### 1. What does a function of the driver do to the hardware?

    ./nvx-exec run _nv028265rm

    [E] executed offline, not hardware: GM107, trace gm107-start (first values), preinit+init+load of stock complete, 0 calls failed (5 invented reads); w
    call: _nv028265rm(gpu, OBJFIFO) returned 0x0; 3 register reads, 0 writes
      arguments chosen by nvx-exec: OBJFIFO+0x1c8 holds the function
    BAR0 in order (R read, W write, function < its callers):
      R 002100 = 00000000  _nv028265rm
      R 002140 = 79810101  _nv028230rm < _nv028265rm
      R 002100 = 00000000  _nv028265rm
    fields written (last value, stock function):
      *MemoryManager+0x498+0x88 <- 0x1  _nv019135rm
      *MemoryManager+0x498+0x88 <- 0x0  _nv019136rm
      (15 writes of access counters, lock state and allocator are left out)
    reads: all 3 register reads returned a value from the trace
    stubbed, with fixed answers: os_get_monotonic_tick_resolution_ns x1, os_get_monotonic_time_ns x1

The first run builds the world: the driver's whole start, offline (about 5 minutes). Later runs load it in seconds. `./nvx-exec --help` has more:
`run 0x20800110` sends an RM control. `who REG` lists the functions that touched a register; it needs one `./nvx-exec sweep` first.
`./nvx-v100 run ...` does the same in the world of a Tesla V100-SXM2, whose trace is in the nvdriver repository; `--other-rom` before `run` takes the V100 VBIOS of the table. Its first run takes 6 to 10 minutes.

What does the driver do with the VBIOS of another GM107 card? `--rom` puts that file on the registers of the recorded card. The start of the driver
in parts is much faster than the whole one: `--stage attach`, then with `--before` only the initialisers that matter. Here the driver looks for the InfoROM
of a Quadro K2200 and gives its version, in 15 seconds (`--blame` would name the function that refused):

    ./nvx-exec run --stage attach --rom K2200.rom --before '_nv060116rm gpu OBJVBIOS' --before '_nv059940rm gpu OBJVBIOS' \
        --before '_nv037356rm gpu OBJINFOROM' 0x20800156 buf=0,0,0,0

The reply is labelled MIXED: a value that comes from the board's own registers is that of the recorded card, not of the K2200.

### 2. What is connected with a register? (needs only the model and Python)

Without the setup: `xz -dk model/model.sqlite.xz; export NVX_MODEL=$PWD/model`

    ./nvx-model causes reg:0x020160 --depth 1 --proven
    ./nvx-model effects cmd:pmu:0x0d:0x00 --depth 1
    ./nvx-model path reg:0x002140 fn:stock:_nv028265rm

    $ ./nvx-model causes reg:0x020160 --depth 1 --proven
    reg:0x020160  (PTHERM.FSRM_2[0] [P])
      <-writes fn:stock:_nv013060rm  E GM107: sweep-gm107.json entry _nv000283rm
    $ ./nvx-model path reg:0x002140 fn:stock:_nv028265rm
    acts on it:
    reg:0x002140  (PFIFO.INTR_EN [P])
      <-reads fn:nvrs:kernel::rmapi_engine::LiveEngine::rc_clear_engine_faults  (kernel::rmapi_engine::LiveEngine::rc_clear_engine_faults [D])  D: src/...
      writes reg:0x002100  (PFIFO.INTR [P])  D: src/nvidia/kernel/rmapi_engine.rs:9693 and 1 more
      <-reads fn:stock:_nv028265rm  (Args: rdi OBJGPU, rsi OBJFIFO. Reads register 0x2100. Returns 0 if byte gpu+0x915 is 0 or byte/u16 gpu+0x918, byte...

The letter after a link is its grade, then comes the place to check. `model/FORMAT.md` explains both.

### 3. Which bytes of a PMU command does the firmware read?

    ./nvx-pmureq layout 0d/00

    1 run(s) of unit 0x0d function 0x00, element size 0x28
    == how the runs ended
      returned status 0x8: 1 run(s): the request as given
    == request bytes that the code read (offsets from request byte 0)
      0x02 1 byte(s), read at 0x26014, 0x260e0
            request[0x2].b8 is compared with 0x0, 0x2, 0x5, 0x6 (at 0x26017, 0x2601b, 0x26021, 0x26025, 0x260e3, 0x260e7 ...)
      0x10 1 byte(s), read at 0x2612b
            request[0x10].b8 is compared with 0x11 (at 0x26131)
    == element size that the code asks for (bytes, with the queue header)
      0x28 or more (at 0x260c8): the request as given
    == surface transfers (DMA)
    == written into the request
      0x04 1 byte(s) at 0x261ba: 0x10
      0x05 1 byte(s) at 0x261a6: 0x8
      0x0c 4 byte(s) at 0x261b3: 0x80

The firmware's own handler ran with a request of zeros. `--request HEX` or `--set OFFSET.WIDTH=VALUE` gives it another one.

### 4. What does the driver do with a byte of the VBIOS?

    ./nvx-vbios explain 0x9161            # a byte of the GTX 750 Ti image; also reg:0x419ed8, a field or _nv000300rm

    byte 0x9161 = 0x90: BIT P + 0x60, entry, offset 0x0; stock: acts
    field:vb:BITP+0x60.entry+0 "control of the shader (SM) unit, register 0x419ed8 = 0x80000f90"
          BIT P + 0x60, 4 byte(s) at 0x9161=0x80000f90
    BACK: where the value comes from
      nothing
    FORWARD: what it reaches
      1 [T] field:vb:BITP+0x60.entry+0 affects reg:0x419ed8
          reg:0x419ed8 "PGRAPH.GPC_BROADCAST.TPC_ALL.MP+0xd8"
          R6: ROM 0x9161 value 0x80000f90 is in the recording as a write to 0x419ed8; argument of _nv013540rm@0x674cd00

See "The VBIOS map" below.

## Kepler: the 470 driver (`--driver 470.256.02`, partial)

The same runner starts `nv-kernel.o_binary` of 470.256.02 through its own entries (`rm_init_rm`, `rm_init_private_state`,
`rm_init_adapter`) and sends RM controls through `rm_ioctl`. What differs between the two versions is one table,
`nvx_profile.py`. The object is named by `NVX_KERNEL_470`; a trace of a Kepler card is needed (`--trace`).

    NVX_KERNEL_470=PATH/nv-kernel.o_binary nvx/nvx-exec --driver 470.256.02 run 0x20801303 buf=0:1,4:9 --trace mmiotrace.txt

**The start does not complete.** On a GT 710 recording `rm_init_adapter` faults in `_nv035175rm` while it handles a reply
of the PMU: the replies are replayed by count, and the emulated driver sends its commands in another order than the
recorded one. The runner releases the locks of the start and keeps what was built; `check --world` names the failed
call. An answer of a control is the answer of that partial state: compare it with the card before you use it.

Two controls were compared with the recorded GT 710: the video memory size (0x20801303, 2002 MiB, equal to `nvidia-smi` on the card) and the clocks
(0x20801004, the values of P-state 8 in the VBIOS, for all 8 domains). `NVX_KERNEL_470` is the file `kernel/nvidia/nv-kernel.o_binary` of NVIDIA's
470.256.02 package; `nvx/setup.sh` does not get it. The MCP tool `stock_run` does not have this option.

## Pascal: the driver with a VBIOS that you choose

There is one public recording of a Pascal card, a Tesla P40 (GP102), and `--chip` makes a world of it for your VBIOS:

    ./nvx-exec run --chip GP104 --rom p4.rom 0x2080a618          # also GP102, GP106; MCP: stock_run with chip and rom

No Pascal card and no other recording is needed. The first run for a file builds its world (4 to 6 minutes).

What comes from where:

- **From the VBIOS:** all its tables. The PCI device and subsystem ids are its ids.
- **From the P40:** every register and fuse, so also the counts of GPCs and memory partitions, the PCI place and BARs, and the model of the PMU's replies.
- **Written in:** for another board than a P40, the chip id (`PMC_BOOT_0`, `PMC_BOOT_42`) and the PCI ids. Each reply says `MIXED`.
- **Set by hand:** two fuses that the recording lacks (`21c04`, `21434`). For another board also `10a0a4` = 0x200: after a reset of the PMU the driver waits for
  bit 9 of this register, and the P40's start never read it. Each reply names all three.
- **Not recorded:** a read of any other missing register returns 0. The reply lists these reads.

**Boards with a fan** (most GeForce cards): the P40 has no fan, so the recording lacks its registers, and the driver's `Fan` initialiser fails. The driver then
runs the other initialisers of that stage one by one, which is why `--patience` is 128 here. The tool does not invent the fan registers.

**A reply that rests on a failed initialiser** says `NOT A NORMAL ANSWER`: when the function read an object whose initialiser failed, or when it succeeded and put
nothing into its buffers. This does not find every effect of a failure: a value that another object should have filled in can still be wrong.

**The test.** `nvx-pascal` compares what `vbios-lab` decodes with what the driver answers from the same file: power policy (limits, and all
other fields), power topology, temperature policy, thermal channels and the INA3221 sensors. Each expected value is the driver's reply. One line for each table and image says equal, different or no answer.

    ./nvx-pascal board1.rom board2.rom ...                        # at most 3 worlds are built at a time

Result of 1 January 2027, one public VBIOS for each row (the laptop row is from 31 December 2026, when the test had four tables):

| Board | Chip | Initialisers that failed | Tables equal |
|---|---|---|---|
| Tesla P40 | GP102 | none | 6 of 6 |
| GTX 1080 Ti | GP102 | `Fan` | 6 of 6 |
| Tesla P4 | GP104 | none | 6 of 6 |
| GTX 1080, Gainward | GP104 | `Fan` | 6 of 6 |
| GTX 1080, NVIDIA | GP104 | `Fan` | 6 of 6; stock adds a power policy on this board ([docs/power-policy.md](../docs/power-policy.md)) |
| GTX 1060 6GB | GP106 | `Fan` | 6 of 6 |
| GTX 1060, laptop | GP106 | none | 4 of 4 |

The same start can build a memory switch with the tables of that board: `nvx/check_memory_switch.py --chip GP104 --rom FILE --mhz 405 3003 --show` prints
stock's script with its order, delays and waits, and compares the words with `vbios-lab memprog` ([docs/memprog.md](../docs/memprog.md)).

The file must be a whole VBIOS. Some public files hold only the first image (about 60 KB); the driver then fails at the start and every table says `no answer`.

### Not working yet: GP107 (GTX 1050, GTX 1050 Ti)

With a GTX 1050 Ti VBIOS, 13 of the driver's initialisers fail, `Fan`, `Perf` and `Pmu` with them. The missing fan explains only `Fan`; the cause of the
others is not known. The tables that the driver still answers have the values of the VBIOS, but the power policy reply is `NOT A NORMAL ANSWER`. So no
GP107 result counts: each reply says `GP107 DOES NOT WORK YET`, and `nvx-pascal` calls its tables `not usable`, never `equal`. The chip stays selectable for work on the cause.

The public recording also lacks many fuse registers (`021000` to `022400`), on the P40 itself too. They read 0.

**Not covered:**

- **GP100:** there is no recording of one. In an earlier try, its chip id on a P40's registers gave no complete start (no clock objects, an empty power policy).
  Needed: a recording of a P100.
- **GV100 with another VBIOS:** `nvx-v100` has its own recording and its VBIOS; `--rom` for that recording is not built. Needed: the same steps as for Pascal.
- **GM200, GM204, GM206:** there is no recording of one, and the GM107 recording with their chip id gives no power or temperature policy. Needed: a recording
  of a GM20x card.

## The tools, and what each one cannot prove

All results come from code that ran or was read on a computer without the card. None of them is a statement about hardware.

| Tool | Answers | Cannot prove |
|---|---|---|
| `nvx-exec` | what a function or RM control of the driver reads, writes and returns, in a world made from a recorded trace | what a card does; also, no access in a run does not mean that the driver never makes it |
| `nvx-pascal` | whether the power, temperature and sensor tables, as `vbios-lab` decodes them, equal what the driver answers for a Pascal file | what a card does: the registers are a P40's. A table that neither reads is not compared |
| `nvx-ctldiff` | which RM controls get another reply from nvdriver than from the driver | that nvdriver is wrong: a difference is a question. No difference is not parity |
| `nvx-replay` | the same for each request that CUDA, Vulkan, OpenGL and nvidia-smi were recorded to send, and what a commit made worse | anything that needs a running engine: "changed: 0" can mean "not seen" |
| `nvx-grcmp` | where nvdriver's graphics setup writes other values than the driver did (GM107; GP10x with the Tesla P40 trace) | that the code works on a card. The list comes from one card, and microcode words (`*`) are not compared |
| `capture/` | which ioctls, mappings and lists a program sends to the driver (see `capture/README.md`) | what a program does with `syscall()`, or what it writes into its command memory without a mapping |
| `nvx-pmureq` | which request bytes a PMU command handler reads, compares and sends to DMA | time, DMA, locks and other tasks, which are models. "Not read" means not read in these runs |
| `nvx-pmufacts` | what one PMU function does on each path, checked against random runs of it | what the callee of a call does, and loops that it cuts. It counts paths that do not return and does not describe them |
| `nvx-layers` | how much of the driver is still unknown, layer by layer | that something "known" holds on hardware: it means that a file shows the evidence |
| `nvx-match` | names of driver functions, by comparing with the open source of the same version | a name of grade `inferred`; also `proven` means that the code matches, not that the behaviour was tested |
| `nvx-meaning` | what small functions are for, read from their whole body | anything with confidence `medium`: those are proposals |
| `nvx-vbios` | what each byte of a GM107 VBIOS is, which functions use it, and which fields and registers its value reaches | what the hardware does with the value. "Never used" means: not in the start of the driver on this board |
| `nvx-model` | all of this joined: driver, firmware, registers, VBIOS reads, nvdriver | that a missing link does not exist, or that a chain of links happens on a card |

**Not tested in this release:** `nvx-replay --chip GV100`, `nvx-ctldiff run gp102`, `nvx-exec sweep` (and `who`, which needs it), and `nvx-match match`.

### Comparing with nvdriver

Take a second clone of nvdriver for the code that you want to test. Tested with master `9af2eb193f63` (27 Dec 2026); older or newer trees may not build in the test programs here.

    ./nvx-ctldiff run gm107 --tree TREE --out OUT && ./nvx-ctldiff report --out OUT
    ./nvx-replay run --tree TREE --chip GM107              # with --base COMMIT: what got worse
    python3 TREE/tools/extract_gv100_firmware.py --rm-object deps/nv-kernel.o_binary --family gm20x --out gm20x.fw
    ./nvx-grcmp TREE HEAD gm107-golden --fw gm20x.fw
    ./nvx-grcmp TREE HEAD gp106                           # needs the Tesla P40 trace
    ./nvx-grcmp TREE HEAD gm107-645 --fw gm20x.fw         # only for a tree with the code of nvdriver #645

`ctldiff/record.tsv` has our own verdicts on the differences that `nvx-ctldiff` found with nvdriver `b82df4d8` (23 Dec 2026).

## The model: proven and inferred

`model/model.sqlite.xz` has 459,021 items and 1,332,787 links. Of the links, 1,173,489 are proven (987,891 read from the files, 184,620 seen when the code ran
offline, 978 seen in recordings) and 159,298 are inferred. Inferred links have the grade `I`; `--proven` leaves them out. Of the names, 13,949 rows are inferred.
"Proven" is about the code of 580.178.04.

It also has what recordings of Tesla P40 cards by others showed. It has no bytes of any recording.

### Building the model again

Build the index first (see "The index"), then:

    git init -q deps/nvdriver-model && git -C deps/nvdriver-model fetch --depth 1 https://github.com/nvdriver/nvdriver e018e0db51b3c7067946c1b758e90c6d42960672
    git -C deps/nvdriver-model checkout FETCH_HEAD
    deps/venv/bin/python3 nvx_fwcensus.py build          # the firmware images, about 3 minutes
    ./nvx-model build                                    # into deps/model-built; NVX_MODEL=$PWD/deps/model-built ./nvx-model ... reads it

The importers are `model/*.py`. They read the index, the firmware list, nvdriver's source, `data/layers.tar.xz` (names and descriptions of functions) and
`data/runs.tar.xz` (saved results of offline runs: which functions ran and which registers they used).

**The rebuilt model is smaller than the shipped one.** Built once from a clean folder on 28 Dec 2026:

| | Shipped | Rebuilt |
|---|---|---|
| Items | 459,021 | 395,728 |
| Links | 1,332,787 | 1,041,630 |
| of them proven | 1,173,489 | 935,472 |

63,436 items and 246,812 links (source, relation, target) are only in the shipped model; 143 items and 1,689 links are only in the rebuilt one. There are two reasons:
- The shipped model comes from an index that also used the object graphs of three started worlds. So the rebuilt one knows fewer objects, fields and targets of
  indirect calls of the driver (273,574 links fewer from `stock_index`).
- The shipped model has 20 more firmware images, from VBIOS files that are not here (20 items fewer from `fw_images`, 17,583 links fewer from `fw_other`).

All other importers give the same number of items and links. With the original index and firmware list, the importers here make exactly the shipped model.

## The recordings

From two cards of the author, a GTX 750 Ti and a Tesla V100, both with the unchanged driver 580.178.04, December 2026. UUIDs, serial numbers and process lists were
masked by `capture/mask.py` while recording; the text `MASK` stands there.

- `recordings/gm107.tar.xz`: 8 programs (nvidia-smi, CUDA) on the GTX 750 Ti. `gv100-smi.tar.xz` and `gv100-cuda.tar.xz`: 5 programs each on the V100.
- `recordings/gm107-start/`: each 32-bit register access while the driver started on the GTX 750 Ti and drew its first work, in order. Not in it: writes to the memory
  window 0x700000 to 0x7fffff, the other BARs, the words of the VBIOS (`PROM`), of the firmware (`FW`) and of the key fuses (`KEY`).
- `data/gm107-graphics-writes.tsv`: the graphics part of it, with the driver function that made each write.

`replay/requests.tsv` also has request numbers, without data, from recordings that nvdriver publishes (`captures/`), one of them from an RTX 4060 Laptop.

Compare a recording with nvdriver's replies: `deps/venv/bin/python3 replay/recording.py --tree TREE deps/recordings/gm107`.

## The VBIOS map

`nvx-vbios` runs the driver's start on the GTX 750 Ti image, follows each byte that it reads, and joins the result with names from NVIDIA's public documents, Nouveau,
nvgpu, envytools, nvdriver and our reading of the driver. `setup.sh` unpacks our result into `deps/vbios/results`, so `explain` works at once:

| File | What |
|---|---|
| `map.tsv` | the 90 tables: where they start, which function reads them, the rule for their size |
| `dictionary.tsv` | 2,112 rows for the fields: offset, bits, value on this board, unit, name, evidence |
| `links.tsv`, `layout-links.tsv` | 11,374 links between fields, functions, fields of the driver's objects and registers, each with a rule, a grade and its evidence |
| `classes.tsv` | what happened to each of the 9,479 bytes that the driver reads: 4,659 decide or set something, 3,253 are unpacked and never used |

    ./nvx-vbios check                      # the results fit together
    ./nvx-vbios check OTHER.rom            # does the map fit another GM107 image? (tested with 78 images)

To make it again (needs "The index" and `gcc` with zlib; about 27 minutes and 1 GB):

    ./nvx-vbios record                     # the start of the driver in the emulator, with each memory access
    ./nvx-vbios follow --work NEW && ./nvx-vbios map --work NEW

**Grades** as in the model, and: `T` a run shows the way of the value (proven for this start), `B` a name from a public source without a check against the driver, `X` the
driver does it differently than the public source says, `-` no meaning known. In the evidence, `repo/` is the nvdriver tree.

**Names and layouts are data:** `data/vbios/layouts.tsv` (the size rules), `rules.tsv`, `registers.tsv`, `helpers.tsv`, and one file for each reviewed source in `names/`, with
`corrections.tsv` above all of them. A wrong name is corrected there; then run `map` again.

**Limits.** One board, one start: code that runs later (a clock change, a display change, a fault) is not in the recording. The follower keeps the label of a register that the code
clears with `xor reg,reg`, so a few links can be wrong. The table layouts are those of GM107; `check` refuses a version that it does not know.

## The index

`nvx-layers`, `nvx-meaning`, `nvx-vbios follow` and `map`, and the matching of controls in `nvx-match` need an index of the driver file. It is a disassembly, so it is not here. Build it (about 20 minutes on 8 cores):

    export VBIOSLAB_CONFIG=$PWD/deps/config.json; p=$PWD/deps/venv/bin/python3
    (cd .. && $p -m vbioslab callsites-prepare)
    $p index/nv_receiver_index.py --vbios-lab .. --ogkm deps/open-gpu-kernel-modules --out deps/nv-receivers.sqlite
    $p index/nv_insn_index.py --vbios-lab .. --receivers deps/nv-receivers.sqlite --out deps/nv-instructions.sqlite
    ./nvx-layers
    ./nvx-meaning deps/nv-receivers.sqlite deps/nv-instructions.sqlite deps/layers/register-names.tsv deps/layers/checked.tsv meaning.tsv

An index built this way types fewer objects than ours, which also used the object graphs of three started worlds (`./nvx-exec py nvx_graph.py`, then `--graph FILE`).

`nvx-pmufacts` needs a list of the firmware images: `deps/venv/bin/python3 nvx_fwcensus.py build` (about 3 minutes), then `./nvx-pmufacts facts pmu.gp102.0x114f698:0x138` (more than a minute).

`nvx-match` compares two object files: `extract` each of `nv-kernel.o_binary` and the `nv-kernel.o` that `make` builds in `deps/open-gpu-kernel-modules/src/nvidia`,
then `match` (see `--help`). `deps/layers/stock-names.tsv` has the result.

## Thanks

To the authors of nvdriver, envytools and nouveau, and to those who published traces and VBIOS images.
