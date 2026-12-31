"""What differs between the driver versions that nvx-exec runs: one row for each version. All code is shared.

A name of a row is a module-level name of nvx_exec.py after use_driver(). A `_nvNNNNNNrm` number means something else in
each version, so no number is shared between rows. None: this version does not need it, or it was not identified.
"""

DEFAULT = "580.178.04"

# 580.178.04. The start is upstream's: its world attaches the GPU, and the GPU manager's state functions start it.
_580 = dict(
    DRIVER="580.178.04",
    OBJECT_SHA256=None,  # upstream's emulator has it (rmapi_binary_emulator.DIGEST)
    OBJECT_VARIABLES=("NV_KERNEL_O_BINARY", "NV_RS_RM_OBJECT"),
    START="upstream",
    READ32="_nv049612rm", WRITE32="_nv049615rm",
    READ_ACCESS="_nv053907rm", WRITE_ACCESS="_nv053912rm",  # (io, 0, 0, offset, value): about 60 blocks around each access
    # Register access helpers: the function that "did" an access is the first caller that is not one of these.
    HELPERS={"_nv049612rm", "_nv049615rm", "_nv049610rm", "_nv049611rm", "_nv049613rm", "_nv049614rm", "_nv053907rm",
             "_nv053912rm", "_nv053913rm", "_nv021029rm", "_nv015884rm", "_nv015885rm", "_nv013539rm", "_nv013540rm",
             "_nv003744rm", "_nv003747rm", "_nv037843rm", "_nv037846rm", "_nv037850rm", "_nv037851rm", "_nv021381rm"},
    # Writers of bookkeeping that every register access or allocation does: counters, lock state, allocator, log.
    BOOKKEEPING={"_nv015884rm", "_nv015885rm", "_nv052743rm", "_nv013539rm", "_nv013540rm", "_nv052687rm",
                 "_nv037843rm", "_nv037851rm"},
    # threadStateInit(record, flags) and threadStateFree(record, flags): each entry of the driver registers its thread, and
    # stock code looks this record up (timeouts, power gating). rm_init_adapter gives the flag 0x80 (device start).
    THREAD_START="_nv059482rm", THREAD_END="_nv059473rm", THREAD_FLAGS=0x80,
    ALLOCATOR="_nv052687rm",  # stock's memory allocator (portMemAllocNonPaged): each call site makes its own kind of block
    CHANNEL_WAIT="_nv019373rm",  # (tracker, number): waits for work that stock itself gave to the copy engine
    PMU_SURFACE="_nv052565rm",  # reads the PMU's queues in video memory (GP10x, GV100)
    # The kernel module's state of the card (nv_state_t): where it is, its BAR0 and BAR2 bus addresses, its PCI handle.
    CARD_STATE=("gpu", 0x9d8), CARD_BARS=(0x90, 0xe0), PCI_HANDLE=0x48,
    # Stock's adapter start (rm_init_adapter) gives the new GPU object its defaults right after the attach, in this part of its
    # code: for example gpu+0x911, with which the graphics load enables the interrupt that does not stall. The part before it
    # is the attach that upstream's world runs; the part after it starts the GPU, which the stages do. (offsets, registers)
    ADAPTER_START=("_nv000790rm", 0x847, 0x919, {"r15": "gpu", "r12": "os"}),
    # Stock code that prepares the world, in this order. gpu+0x4118 is the event queue that _nv031220rm (GPU PreInit) creates;
    # without it most engine initialisers fault. A stage name is that state initialiser or loader of every GPU child object.
    # OBJECT@SLOT is the function in that field of the object (it differs by chip). "locked" steps run with the GPU lock held.
    VBIOS_IMAGE="_nv059933rm",  # takes an image from the platform
    VBIOS_STEPS=["_nv060116rm gpu OBJVBIOS", "_nv059940rm gpu OBJVBIOS"],  # after the image: parse it, GPIO table (_nv000790rm)
    PREPARE=[("", "_nv006750rm gpu+0x4118 gpu 0 gpu"), ("locked", "PreInitLocked"), ("", "PreInitUnlocked"),
             ("locked", "_nv045275rm gpu MemorySystem"), ("locked", "MemorySystem@0xef0"), ("locked", "MemoryManager@0x340"),
             ("locked", "InitLocked"), ("", "InitUnlocked"), ("locked", "PreLoad"), ("locked", "Load"), ("locked", "PostLoad")],
    VOID_CALLS=("_nv045275rm gpu MemorySystem",),
    # The GPU manager's own steps, as in RmInitAdapter: each takes the GPU lock and walks the engines in stock's order for the
    # chip. A step that fails is undone, and the calls of PREPARE for that step (STAGE_CALLS) run one by one instead.
    STAGES=[("preinit", "_nv031503rm gpu"), ("init", "_nv031501rm gpu"), ("load", "_nv031502rm gpu 0")],
    STAGE_CALLS={"preinit": slice(0, 3), "init": slice(3, 8), "load": slice(8, None)},
    LOCK="_nv054115rm 0 0x400000", UNLOCK="_nv054117rm 0 0",
    # The first registers that stock's PreInit reads (chip branding fuses). In a trace they follow the VBIOS power-on script.
    # A trace whose fuse page (0x21000-0x21fff, it has serial numbers) was removed before publication has the reads around
    # them. GV100 reads one fuse, 0x21568.
    PREINIT_READS=[[0x21568, 0x21510, 0x2133c], [0x1373a0, 0x1074, 0x1373a0], [0x1373a0, 0x21568, 0x1373a0]],
)

PROFILES = {"580.178.04": _580}


def names(version):
    row = dict(PROFILES[version])
    row["STAGE_CALLS"] = {stage: row["PREPARE"][part] for stage, part in row["STAGE_CALLS"].items()}
    # They read and write the interrupt enables; that is not part of the work of a control.
    row["GPU_LOCK"] = {row[k].split()[0] for k in ("LOCK", "UNLOCK") if row[k]}
    return row
