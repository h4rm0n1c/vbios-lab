"""Start a driver offline through its own entries, as the Linux kernel module does (nv-pci.c probe, then the first open):
rm_init_rm, rm_init_private_state, rm_init_adapter, and rm_ioctl for a client's requests.

Every function of the RM object runs as it is. This file supplies what the kernel module gives it: the nv_state_t of the
card (layout: LAYOUT of the driver's row in nvx_profile.py, from nv.h of its open layer) and the os_* and nv_* services.
A service without a model here stops the run with its name. nvx_exec.py's World is used unchanged on top of this: it
installs the register, memory and PCI-configuration models.
"""
import re
import struct
import sys
import types

LOCK = 0x4d000800  # any address that is not zero: the handle of every lock
PAGE = 0x1000
FILE = 100  # the descriptor of the control node in the client's requests
ADMIN = 1


def printf(E, text, argument):
    """text with C conversions; argument(n) is the n-th variable argument (a 64-bit word)."""
    used = []

    def convert(m):
        flags, length, kind = m.group(1), m.group(2), m.group(3)
        if kind == "%":
            return "%"
        value = argument(len(used))
        used.append(value)
        if kind == "s":
            return E.text(value) if value else "(null)"
        if kind == "c":
            return chr(value & 0xff)
        if kind == "p":
            return f"{value:#x}"
        value &= (1 << 64) - 1 if length in ("l", "ll", "z") else 0xffffffff
        if kind in "di" and value >> (63 if length else 31):
            value -= 1 << (64 if length else 32)
        return ("%" + flags + {"u": "d", "i": "d"}.get(kind, kind)) % value
    return re.sub(r"%([-+ #0-9.]*)(hh|h|ll|l|z)?([diuxXcsp%])", convert, text)


def variadic(E, fixed, registers):
    """argument(n) of a variadic function with `fixed` fixed parameters, from the hook's six registers and the stack."""
    return lambda n: registers[fixed + n] if fixed + n < 6 else E.stack_argument(fixed + n - 6)


def va_list(E, address):
    """argument(n) of a va_list (x86-64: gp_offset, fp_offset, overflow_arg_area, reg_save_area)."""
    gp, _fp, overflow, saved = struct.unpack("<IIQQ", E.read(address, 24))
    return lambda n: E.q(saved + gp + 8 * n) if gp + 8 * n < 48 else E.q(overflow + 8 * (n - (48 - gp) // 8))


def services(E, state, os_state, nv_states):
    """{external name: handler}."""
    def out(address, value, size=4):
        if address:
            E.write(address, (value & (1 << 8 * size) - 1).to_bytes(size, "little"))

    def ok(a):
        return 0

    def alloc_mem(a):
        if a[1] > 0x4000000:
            E.wq(a[0], 0)
            return 0x51  # NV_ERR_NO_MEMORY
        E.wq(a[0], E.allocate(a[1], 0xcc))
        return 0

    def copy(a):
        E.write(a[0], E.read(a[1], a[2] & 0xffffffff))
        return a[0]

    def fill(a):
        E.write(a[0], bytes([a[1] & 0xff]) * (a[2] & 0xffffffff))
        return a[0]

    def compare(a):
        left, right = (E.read(a[i], a[2] & 0xffffffff) for i in (0, 1))
        return 0 if left == right else 1 if left > right else 0xffffffff

    def log(text):
        state["diag"].append(text.strip())

    def nv_printf(a):
        log(printf(E, E.text(a[1], 512), variadic(E, 2, a)))
        return 0

    def snprintf(a, argument=None):
        text = printf(E, E.text(a[2], 512), argument or variadic(E, 3, a)).encode()
        size = a[1] & 0xffffffff
        if a[0] and size:
            E.write(a[0], text[:size - 1] + b"\0")
        return len(text)

    def string_copy(a):
        E.write(a[0], E.text(a[1], 0x1000).encode() + b"\0")
        return a[0]

    def string_compare(a):
        left, right = E.text(a[0], 0x1000), E.text(a[1], 0x1000)
        return 0 if left == right else 1 if left > right else 0xffffffff

    def strtoul(a):
        m = re.match(r"\s*(0[xX][0-9a-fA-F]+|[0-9]+)", E.text(a[0]))
        if a[1]:
            out(a[1], a[0] + (m.end() if m else 0), 8)
        return int(m.group(1), 0) if m else 0

    def pointer(value):
        def handler(a):
            E.wq(a[0], value)
            return 0
        return handler

    def new_page_record(bytes_, contiguous, size=PAGE):
        index = os_state["next"]
        os_state["next"] += 1
        base = 0x100000000 + 0x10000000 * index  # bus address of host memory
        cookie = E.allocate(16)
        E.wq(cookie, index)
        os_state["pages"][cookie] = dict(index=index, base=base, bytes=bytes_, backing=None)
        return cookie, base

    def alloc_pages(a):  # (nv, page_count, contiguous, cache_type, zeroed, pte_array, &priv)
        count, contiguous = a[1] & 0xffffffff, a[2] & 0xff
        cookie, base = new_page_record(count * PAGE, contiguous)
        for entry in range(1 if contiguous else count):
            E.wq(a[5] + 8 * entry, base + entry * PAGE)
        E.wq(E.stack_argument(0), cookie)
        return 0

    def free_pages(a):  # (nv, page_count, contiguous, cache_type, priv)
        os_state["pages"].pop(a[4], None)
        return 0

    def kernel_mapping(a):  # (nv, priv, page_index, page_offset, size, &priv): the address
        record = os_state["pages"][a[1]]
        if record["backing"] is None:
            record["backing"] = E.allocate(record["bytes"] + PAGE) + PAGE - 1 & ~(PAGE - 1)
        return record["backing"] + a[2] * PAGE + (a[3] & 0xffffffff)

    def get_file_private(a):  # (fd, ctl, &os_private)
        E.wq(a[2], nv_states["file"])
        return nv_states["file"]

    def current_time(a):
        out(a[0], 1700000000)
        out(a[1], 0)
        return 0

    def wall(value):
        def handler(a):
            out(a[0], value)
            return 0
        return handler

    def not_supported(a):
        return 0x56

    table = {
        "os_alloc_mem": alloc_mem, "os_free_mem": ok, "os_mem_copy": copy, "os_mem_set": fill, "os_mem_cmp": compare,
        "os_memcpy_from_user": lambda a: (copy(a), 0)[1], "os_memcpy_to_user": lambda a: (copy(a), 0)[1],
        "os_string_copy": string_copy, "os_string_compare": string_compare, "os_string_length": lambda a: len(E.text(a[0], 0x1000)),
        "os_strtoul": strtoul, "nv_printf": nv_printf, "out_string": lambda a: log(E.text(a[0], 512)) or 0,
        "os_snprintf": snprintf, "os_vsnprintf": lambda a: snprintf(a, va_list(E, a[3])),
        "os_dbg_init": ok, "os_dbg_set_level": ok, "os_dbg_breakpoint": ok, "os_dump_stack": ok,
        "nv_log_error": lambda a: log(f"Xid {a[1]}: " + printf(E, E.text(a[2], 512), va_list(E, a[3]))) or 0,
        "os_alloc_mutex": pointer(LOCK), "os_alloc_spinlock": pointer(LOCK), "os_alloc_semaphore": lambda a: LOCK,
        "os_alloc_wait_queue": pointer(LOCK),
        **{f"os_{n}": ok for n in ("free_mutex", "acquire_mutex", "cond_acquire_mutex", "release_mutex", "free_spinlock",
                                   "acquire_spinlock", "release_spinlock", "free_semaphore", "acquire_semaphore",
                                   "cond_acquire_semaphore", "release_semaphore", "free_wait_queue", "wait_uninterruptible",
                                   "wake_up", "schedule", "delay", "delay_us", "flush_work_queue", "registry_init",
                                   "is_isr", "is_efi_enabled", "is_grid_supported", "is_vgx_hyper", "is_nvswitch_present",
                                   "queue_work_item", "add_record_for_crashLog", "delete_record_for_crashLog",
                                   "flush_cpu_cache_all", "flush_user_cache", "get_cpu_number", "allow_priority_override",
                                   "disable_console_access", "enable_console_access", "pci_remove_supported")},
        "os_semaphore_may_sleep": lambda a: 1,
        "os_get_current_thread": pointer(0x1234), "os_get_current_process": lambda a: 4242,
        "os_get_current_process_name": lambda a: E.write(a[0], b"nvx\0") or 0,
        "os_unmap_kernel_space": ok, "os_map_user_space": lambda a: 0, "os_unmap_user_space": ok,
        "os_get_grid_csp_support": ok, "nv_get_current_irq_type": ok, "os_get_address_space_info": not_supported,
        "nv_get_dma_start_address": ok, "nv_get_ibmnpu_genreg_info": not_supported,
        "nv_get_ibmnpu_relaxed_ordering_mode": not_supported,
        # No IOMMU: the bus address of host memory is its physical address.
        **{f"nv_dma_{n}": ok for n in ("map_pages", "unmap_pages", "map_alloc", "unmap_alloc", "cache_invalidate",
                                       "enable_nvlink")},
        "os_is_administrator": lambda a: ADMIN, "os_get_euid": wall(0 if ADMIN else 1000),
        "os_get_current_time": current_time, "os_get_current_tick": lambda a: 1000000, "os_get_current_tick_hr": lambda a: 1000000,
        "os_get_tick_resolution": lambda a: 1000000, "os_get_cpu_count": lambda a: 4,
        "os_get_cpu_frequency": lambda a: 2000000000, "os_get_num_phys_pages": lambda a: 0x400000,
        "os_get_random_bytes": lambda a: E.write(a[0], b"\x11" * (a[1] & 0xffff)) or 0,
        "os_get_version_info": not_supported, "os_get_acpi_rsdp_from_uefi": lambda a: 0, "os_get_smbios_header": not_supported,
        "os_call_vgpu_vfio": not_supported, "os_numa_memblock_size": not_supported, "os_call_nv_vmbus": not_supported,
        "nv_alloc_pages": alloc_pages, "nv_free_pages": free_pages, "nv_alloc_kernel_mapping": kernel_mapping,
        "nv_free_kernel_mapping": ok,
        "nv_get_adapter_state": lambda a: nv_states["gpu"], "nv_get_ctl_state": lambda a: nv_states["ctl"],
        "nv_get_file_private": get_file_private, "nv_put_file_private": ok, "nv_get_dev_minor": lambda a: 0,
        "nv_requires_dma_remap": ok, "nv_set_dma_address_size": ok, "nv_get_os_type": ok,
        "nv_is_chassis_notebook": ok, "nv_is_gpu_accessible": lambda a: 1, "nv_get_screen_info": ok,
        "nv_is_rm_firmware_active": ok, "nv_is_rm_firmware_supported_os": ok, "nv_dynamic_power_available": ok,
        "nv_start_rc_timer": ok, "nv_stop_rc_timer": ok, "nv_indicate_idle": ok, "nv_indicate_not_idle": ok,
        "nv_idle_holdoff": ok, "nv_audio_dynamic_power": ok, "nv_allow_runtime_suspend": ok, "nv_disallow_runtime_suspend": ok,
        "nv_s2idle_pm_configured": ok, "nv_platform_supports_s0ix": ok, "nv_set_primary_vga_status": not_supported,
        "nv_acpi_methods_init": ok, "nv_acpi_methods_uninit": ok, "nv_acpi_is_battery_present": not_supported,
        **{f"nv_acpi_{n}": not_supported for n in ("method", "dsm_method", "rom_method", "ddc_method", "dod_method",
                                                   "mux_method", "get_powersource")},
        "nv_get_firmware": ok, "nv_i2c_add_adapter": lambda a: LOCK, "nv_i2c_del_adapter": ok,
        "nvlink_assert": ok, "nvlink_malloc": lambda a: E.allocate(a[0]), "nvlink_free": ok, "nvlink_memset": fill,
        "nvlink_memcpy": copy, "nvlink_strcmp": string_compare, "nvlink_strcpy": string_copy,
        "nvlink_strlen": lambda a: len(E.text(a[0], 0x1000)), "nvlink_sleep": ok, "nvlink_is_fabric_manager": ok,
    }
    return table


def emulator(rbe):
    """The driver object, loaded and relocated, with what World takes from upstream's harness."""
    return types.SimpleNamespace(E=rbe.Emulator(), HOOKS={}, state={"diag": []}, gpu_state={"registers": {}},
                                 _first_reads=[], V100_PCI=None)


def controls(E):
    """{control number: (parameter size, handler)} from the export tables of the object's classes: entries of 32 bytes with
    the handler, its flags, the number, the parameter size and the class record."""
    found = {}
    for base, size in E.tables:
        blob = E.read(base, size)
        for at in range(0, size - 0x1f, 8):
            function, _flags, number, length, record = struct.unpack_from("<QQIIQ", blob, at)
            if (function in E.entry_names and record and number >> 16 in (0, 0x80, 0x2080, 0x2081) and number & 0xffff
                    and length < 0x100000 and any(b <= record < b + n for b, n in E.tables)):
                found.setdefault(number, (length, E.entry_names[function]))
    return found


def build(crb, layout, pci, bar0, pci_handle):
    """The nv_state_t of this card and of the control node, and the services. Returns the dict that World uses."""
    E, rbe = crb.E, sys.modules["rmapi_binary_emulator"]
    crb.V100_PCI = pci
    E.tables = [(rbe.BASES[name], len(E.pristine[name])) for name in (".data",)]
    E.tables.append((rbe.BASES[".rodata"], len(rbe.read_elf64_section(rbe.ORIGINAL, ".rodata"))))
    os_state = {"pages": {}, "next": 0}
    nv_states = {}
    for name, handler in services(E, crb.state, os_state, nv_states).items():
        if name in E.externals:
            crb.HOOKS[name] = E.install(name, handler)

    def map_kernel_space(a):  # replaced by World's model of BAR0 and BAR2 before the driver runs
        raise AssertionError("unexpected external os_map_kernel_space before the register model")
    crb.HOOKS["os_map_kernel_space"] = E.install("os_map_kernel_space", map_kernel_space)
    E.cpu.mem_map(bar0, PAGE)

    def state(flags):
        nv = E.allocate(layout["size"])
        E.wd(nv + layout["flags"], flags)
        E.wq(nv + layout["os_state"], E.allocate(0x2000))  # nv_linux_state_t of the module
        return nv
    nv, ctl = state(0), state(layout["NV_FLAG_CONTROL"])
    for field in ("domain", "bus", "slot", "function", "vendor", "device", "subsystem_vendor", "subsystem"):
        at, size = layout[field]
        E.write(nv + at, pci[field].to_bytes(size, "little"))
    E.wq(nv + layout["handle"], pci_handle)
    for index, (address, size) in enumerate(pci["bars"]):
        bar = nv + layout["bars"] + layout["bar_size"] * index
        E.wq(bar + layout["bar_cpu_address"], address)
        E.wq(bar + layout["bar_bytes"], size)
        E.wq(bar + layout["bar_strapped"], size)
        E.wd(bar + layout["bar_offset"], (0x10, 0x14, 0x1c)[index])
    E.wq(nv + layout["regs"], nv + layout["bars"])
    E.wq(nv + layout["fb"], nv + layout["bars"] + layout["bar_size"])
    E.wd(nv + layout["interrupt_line"], pci["irq"])
    E.wq(nv + layout["dma_dev"], E.allocate(0x200))
    E.wq(nv + layout["queue"], E.allocate(0x200))
    # nvidia_stack_t: the second stack that the object addresses through RBP. It grows down from `top`.
    sp = E.allocate(0x20)
    E.wd(sp, 0x20)
    E.wq(sp + 8, rbe.STACK + 0x80000)
    nv_states.update(gpu=nv, ctl=ctl, file=E.allocate(0x1000))
    seq = Sequence(E, sp, nv, ctl, nv_states["file"])
    return {"crb": crb, "E": E, "seq": seq, "nv": nv, "rm_handles": {}, "os_state": os_state, "client": {},
            "hc": 0, "objects": {"sp": sp, "nv": nv, "ctl": ctl}}


class Sequence:
    """A client's requests through rm_ioctl on the control node (NVOS21 allocation, NVOS54 control)."""
    gpu = 0

    def __init__(self, E, sp, nv, ctl, file):
        self.E, self.sp, self.nv, self.ctl, self.file = E, sp, nv, ctl, file

    def ioctl(self, escape, block):
        address = self.E.allocate(len(block) + 16)
        self.E.write(address, block)
        status = self.E.call("rm_ioctl", self.sp, self.ctl, self.file, escape, address, len(block)) & 0xffffffff
        return status, self.E.read(address, len(block))

    def user(self, data):
        if not data:
            return 0
        address = self.E.allocate(len(data) + 16)
        self.E.write(address, data)
        return address

    def alloc(self, root, parent, new, klass, params=None):
        """NV_ESC_RM_ALLOC: (status, handle)."""
        block = struct.pack("<IIIIQII", root, parent, new, klass, self.user(params), 0, 0)
        status, reply = self.ioctl(0x2b, block)
        fields = struct.unpack("<IIIIQII", reply)
        return status or fields[5], fields[2]

    def open(self, handles):
        """A client with its device and subdevice, as nvidia-smi makes them: fills handles {class: handle}."""
        parent = 0
        for klass, params in ((0, None), (0x80, bytes(56)), (0x2080, bytes(4))):
            status, handle = self.alloc(handles.get(0, 0), parent, 0 if not klass else 0x1000 + klass, klass, params)
            if status:
                raise RuntimeError(f"stock refused to allocate class {klass:#06x}: status {status:#x}")
            handles[klass] = parent = handle
        return handles[0]

    def control(self, client, obj, command, params=None, size=0):
        """NV_ESC_RM_CONTROL: (status, parameters after the call)."""
        address = self.user(params)
        status, reply = self.ioctl(0x2a, struct.pack("<IIIIQII", client, obj, command, 0, address, size, 0))
        return status or struct.unpack_from("<I", reply, 28)[0], self.E.read(address, size) if address else b""
