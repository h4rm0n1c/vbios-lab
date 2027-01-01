"""All semantic decoders for one image: BIT tokens, tables behind BIT 'P', DCB/CCB, InfoROM location."""
import os
import bit, display, tables, perf, power, catalogue, clocks as clk
import kepler as k470
import memory
import gpio, therm, pwrtables, pwrpolicy, boardext, initscript, dcb43, clockrange, limits, lowpower, memclock, power_counter, board_power
from container import inforom, resolve, u16, u32
from evidence import section

def _by_version(table):
    """A decoder that chooses by the table's version byte: {version: decoder}, None = the fallback, which
    reports versions it does not know as unsupported."""
    def dec(b, a, ctx):
        f = table.get(b[a] if 0 <= a < len(b) else None, table[None])
        return f(b, a, ctx)
    return dec

TABLES = (  # name, 'P' field, decoder (b, a, ctx), evidence of the pointer
    ("pstate", "perf_table_ptr", _by_version({0x50: lambda b, a, c: clk.pstate50_detail(perf.pstate50(b, a, c["clock_domains"]),
                                                                                        c["clock_domains"]),
                                              None: lambda b, a, c: tables.pstate40(b, a, c["family"], c["interpretation"])}), "bit-P"),
    ("thermal", "thermal_table_ptr", lambda b, a, c: tables.thermal(b, a), "bit-P"),
    ("voltage_map", "voltage_map_table_ptr", _by_version({**{v: lambda b, a, c: clk.vfe(b, a) for v in range(0x30, 0x40)},
                                                          0x10: lambda b, a, c: power.vmap10(b, a),
                                                          None: lambda b, a, c: tables.vmap20(b, a)}), "bit-P-vmap"),
    ("virtual_pstate", "virtual_pstate_table_ptr", _by_version({
        0x20: lambda b, a, c: clk.vpstate20_detail(b, a, perf.vpstate2x(b, a, c["clock_domains"])),
        0x21: lambda b, a, c: perf.vpstate2x(b, a, c["clock_domains"]),
        None: lambda b, a, c: clk.vpstate10_detail(b, a, k470.vpstate10(b, a, catalogue.generation_of(c["family"])))}),
     "bit-P-vpstate"),
    ("power_policy", "power_policy_table_ptr", lambda b, a, c: k470.power_policy(b, a), "bit-P-power"),
    ("perf_test_spec", "perf_test_spec_table_ptr", lambda b, a, c: tables.perf_test_spec(b, a), "bit-P-pts"),
    ("factory_oc", "factory_oc_table_ptr", lambda b, a, c: perf.factory_oc_semantics(tables.factory_oc(b, a), c["clock_domains"]), "foc"),
    ("voltage", "voltage_table_ptr", lambda b, a, c: k470.vdt50(b, a, catalogue.generation_of(c["family"])), "bit-P"),
    ("voltage_device", "voltage_device_table_ptr", lambda b, a, c: power.voltage_device(b, a), "bit-P-public"),
    ("voltage_rail", "voltage_rail_table_ptr", lambda b, a, c: power.voltage_rail(b, a), "bit-P-public"),
    ("power_sensors", "power_sensors_table_ptr",
     lambda b, a, c: k470.power_sensors(b, a, c["base"], catalogue.generation_of(c["family"])), "bit-P-power"),
    ("boost", "boost_table_ptr", lambda b, a, c: perf.boost(b, a), "bit-P-public"),
    ("cstep", "cstep_table_ptr", lambda b, a, c: perf.cstep(b, a), "bit-P-public"),
    # 0.5.0 board stream
    ("thermal_device", "thermal_device_table_ptr", lambda b, a, c: therm.thermal_device(b, a), "bit-P-board"),
    ("thermal_channel", "thermal_channel_table_ptr",
     lambda b, a, c: therm.thermal_channel(b, a, c["out"].get("thermal_device")), "bit-P-board"),
    ("thermal_adjustment", "thermal_adjustment_table_ptr", lambda b, a, c: therm.thermal_adjustment(b, a), "bit-P-board"),
    ("thermal_policy", "thermal_policy_table_ptr", lambda b, a, c: therm.thermal_policy(b, a), "bit-P-board"),
    ("thermal_monitor", "thermal_monitor_table_ptr", lambda b, a, c: therm.thermal_monitor(b, a), "bit-P-board"),
    ("voltage_policy", "voltage_policy_table_ptr", lambda b, a, c: pwrtables.voltage_policy(b, a), "bit-P-board"),
    ("power_topology", "power_topology_table_ptr", lambda b, a, c: pwrtables.power_topology(b, a), "bit-P-board"),
    ("power_leakage", "power_leakage_table_ptr", lambda b, a, c: pwrtables.power_leakage(b, a), "bit-P-board"),
    # 0.9.8
    ("pstate_memory_clock", "pstate_memory_clock_table_ptr", lambda b, a, c: boardext.pstate_memory_clock(b, a), "bit-P-ext"),
    ("fan_cooler", "fan_cooler_table_ptr", lambda b, a, c: boardext.fan_cooler(b, a), "bit-P-ext"),
    ("fan_policy", "fan_policy_table_ptr", lambda b, a, c: boardext.fan_policy(b, a), "bit-P-ext"),
    ("didt", "didt_table_ptr", lambda b, a, c: boardext.didt(b, a, catalogue.generation_of(c["family"])), "bit-P-ext"),
    ("fan_test", "fan_test_table_ptr", lambda b, a, c: boardext.fan_test(b, a), "bit-P-ext"),
    ("lpwr_index", "lpwr_index_table_ptr", lambda b, a, c: lowpower.index(b, a), "bit-P-lpwr"),
    ("lpwr_pcie", "lpwr_pcie_table_ptr", lambda b, a, c: lowpower.pcie(b, a), "bit-P-lpwr"),
    ("lpwr_pcie_host", "lpwr_pcie_host_table_ptr", lambda b, a, c: lowpower.pcie_host(b, a), "bit-P-lpwr"),
    ("lpwr_graphics", "lpwr_graphics_table_ptr", lambda b, a, c: lowpower.graphics(b, a), "bit-P-lpwr"),
    ("lpwr_memory", "lpwr_memory_table_ptr", lambda b, a, c: lowpower.memory(b, a), "bit-P-lpwr"),
    ("lpwr_gc6", "lpwr_gc6_table_ptr", lambda b, a, c: lowpower.gc6(b, a), "bit-P-lpwr"),
)
NOT_DECODED = {
    "Memory tables: unknown fields; the board's strap": "memory.py keeps fields without a public name raw; the "
        "strap that selects a configuration is a hardware value, not in the file (profile --strap N)",
    "Voltage Device 5.0 entries and non-PWM modes": "no layout established (#1416 reads the header only)",
    "VFE (P+0x20 0x3X) units: output-range, coefficient, criteria and fuse scale encodings": "stock copies the dwords "
        "raw; no source establishes the number format (clocks.vfe keeps them raw)",
    "Clock Programming: the FLL dwords; which of the two stock 0x10 readers runs": "positions only (clocks.clock_programming)",
    "Deep idle table ('P' +0x88), clock table 'C' +0x1c, idle sequence table ('P' +0x90)": "stock has no reader for the first; the "
        "fields of the other two have no name",
    "P-state 5.0 base byte +1; vP-state 2.x clock bits 14..27 (copied by stock) and 28..31; vP-state "
        "0x21": "not established (no stock P-state 5.0 reader read; 0x21 reader _nv013054rm not read)",
    "Boost / CSTEP on Pascal and later, other versions than 0x11 / 0x10": "not established",
    "Power Policy 0x4X": "stock has a separate parser (_nv013041rm), not derived",
    "Voltage Device Table 0x50 mode 1 GPIO pins (entry bytes 0, 1)": "R470 looks the GPIO up from them; meaning not derived",
    "Power Sensors version 0x20: bytes 13 and on of a sensor chip entry, header bytes 4 and on": "not established (R470 reads INA3221 "
        "words at +13, +17, +19 on Kepler; meanings not derived)",
    "BIT 'M' version 3": "stock needs 33 bytes; layout not derived (no image Fermi to Volta has it)",
    "InfoROM contents (JFFS objects)": "location only",
    "Thermal Device 0x2X, Thermal Channel 0x2X, Thermal Policy 0x20 / 0x30": "positional or not decoded (no corpus "
        "table; stock layout read only in part)",
    "Init-script operands, the boot-script segment ('I' +0x18), macros and condition tables": "framing only: opcode "
        "lengths, never operand values",
    "DCB 4.3 sub-tables (CCB, connector, GPIO behind 32-bit pointers)": "read with the 4.x sub-table layouts; no image "
        "with DCB 4.3 known",
}

def clocks(b, base, exp, toks):
    """The Clocks table behind BIT 'C' version 2 dword 2 (clocks_table_ptr)."""
    C = toks.get("C")
    ptr = (C or {}).get("fields", {}).get("clocks_table_ptr") if (C or {}).get("version") == 2 else None
    if not ptr:
        return section("absent", ["bit-C"], reason="no BIT 'C' version 2 clocks table pointer")
    a = base + resolve(ptr, exp)
    out = clk.clock_domain_detail(b, a, perf.clock_domains(b, a))
    out["rel"], out["evidence"] = a - base, ["bit-C"] + out["evidence"]
    return out

def clock_programming(b, base, exp, toks, cd):
    """The Clock Programming table behind BIT 'C' version 2 dword 3, with the master / slave relationships."""
    C = toks.get("C")
    ptr = (C or {}).get("fields", {}).get("clock_programming_ptr") if (C or {}).get("version") == 2 else None
    if not ptr:
        return section("absent", ["bit-C"], reason="no BIT 'C' version 2 clock programming pointer")
    a = base + resolve(ptr, exp)
    out = clk.clock_programming(b, a)
    out["rel"], out["evidence"] = a - base, ["bit-C"] + out["evidence"]
    rel = clk.relationships(cd, out)
    if rel:
        out["relationships"] = rel
    return out

def table_of_bit_c(b, base, exp, bitdir, off, what, decoder):
    """A table behind a dword of BIT 'C' version 2. The pointer is read from the token data here; the decoded 'C' token keeps
    that dword under `unknown`, as before."""
    C = next((t for t in (bitdir or {}).get("tokens", []) if t["id"] == "C"), None)
    if not C or C["version"] != 2:
        return section("absent", ["bit-C"], reason="no BIT 'C' version 2 token")
    a = base + C["rel"]
    ptr = u32(b[a:a + (C["size"] or 0)], off) if 0 <= a <= len(b) else None
    if not ptr:
        return section("absent", ["bit-C"], reason="no %s pointer in BIT 'C' version 2 (dword at +0x%02x)" % (what, off))
    a = base + resolve(ptr, exp)
    out = decoder(b, a)
    out["pointer"], out["rel"], out["evidence"] = ptr, a - base, ["bit-C"] + out["evidence"]
    return out

def fll_table(b, base, exp, bitdir):
    """The FLL (NAFLL) table behind BIT 'C' version 2 dword 4 (+0x10)."""
    return table_of_bit_c(b, base, exp, bitdir, 0x10, "FLL table", clk.fll_table)

def pll_info(b, base, exp, toks):
    """BIT 'C' v1 PLL limits; only the stock 0x40 layout is decoded."""
    C = toks.get("C")
    ptr = (C or {}).get("fields", {}).get("pll_info_ptr") if (C or {}).get("version") == 1 else None
    if not ptr:
        return section("absent", ["bit-C"], reason="no BIT 'C' version 1 PLL-info pointer")
    return pll_table(b, base, exp, ptr)

def pll_table(b, base, exp, ptr):
    """The PLL info table behind a BIT 'C' pointer (version 1 +8, version 2 +0)."""
    a = base + resolve(ptr, exp)
    ev = ["bit-C", "pll-info"]
    if a < 0 or a + 5 > len(b):
        return section("truncated", ev, reason="PLL-info header ends past file", rel=a-base)
    version, hs, es, count, size = b[a:a+5]
    if version != 0x40:
        return section("unsupported", ev, reason="PLL-info version 0x%02x" % version, version=version, rel=a-base)
    if hs < 5 or es < 11:
        return section("refused", ev, reason="header size < 5 or entry size < 11", version=version, rel=a-base)
    end = a + hs + es * count
    if end > len(b):
        return section("truncated", ev, reason="PLL-info entries end past file", version=version, rel=a-base,
                       header={"header_size":hs,"entry_size":es,"entry_count":count,"record_size":size})
    entries=[]
    for i in range(count):
        e=a+hs+i*es; ident=b[e]; p=u16(b,e+1); r=base+resolve(p,exp)
        row={"id":ident,"register":"0x%06x" % u32(b,e+3) if u32(b,e+3) else None,"reference_max_mhz":u16(b,e+7),"reference_min_mhz":u16(b,e+9),
             "record_ptr":p,"record_rel":r-base}
        # an 11-byte entry (Tesla to Kepler) is the first 11 bytes of the 16-byte one: one limit record, no switch points
        sets = b[e+11] if es >= 16 else 1
        if es >= 16:
            row["record_count"] = sets
            if sets == 2: row.update(switch_low_mhz=u16(b,e+12),switch_high_mhz=u16(b,e+14))
            elif b[e+12:e+16] != bytes(4): row["unknown"] = [[12,4,u32(b,e+12)]]
        need = 14 if size == 14 else 16
        def limits(r):
            v=[u16(b,r+j*2) for j in range(4)]; m=list(b[r+8:r+14]); tail=u16(b,r+14) if need == 16 else None
            return {"vco_min_mhz":v[0],"vco_max_mhz":v[1],"input_min_mhz":v[2],"input_max_mhz":v[3],
                    "m_min":m[0],"m_max":m[1],"n_min":m[2],"n_max":m[3],"p_min":m[4],"p_max":m[5],"raw_word_14":tail}
        if r < 0 or r+need > len(b): row["record_status"]="truncated"
        else:
            row.update(record_status="decoded",record=limits(r))
            if sets == 2:
                if r+size+need <= len(b): row["record_2"]=limits(r+size)
                else: row["record_2_status"]="truncated"
            elif sets > 2: row["records_not_decoded"]=sets-1
        entries.append(row)
    return section("decoded",ev,version=version,rel=a-base,header={"header_size":hs,"entry_size":es,"entry_count":count,"record_size":size},entries=entries,
                   note="register: the PLL's address (null: the table gives none)" + (
                        "; 0x137000 is the GPC PLL, which makes the core clock (GPC2CLK)" + ". Which clock the other PLLs make is not established here"
                        if any(x["register"] == "0x137000" for x in entries) else ". Which clock each PLL makes is not established here")
                        + ". Entries of less than 16 bytes have one record and no switch clocks. With two records, stock uses "
                        "record above switch_high_mhz, record_2 below switch_low_mhz, and between them the one in use. "
                        "raw_word_14: meaning not established")

def noise_aware_pll(b, base, exp, toks):
    C = toks.get("C")
    ptr = C["fields"].get("noise_aware_pll_table_ptr") if C and C["status"] == "decoded" else None
    if not ptr:
        return section("absent", ["napll"], reason="no pointer in BIT 'C' version 1 +14")
    a = base + resolve(ptr, exp)
    out = boardext.noise_aware_pll(b, a)
    out["rel"] = a - base
    return out

# Kepler: sections whose R470 reader matches the R580 reader the decoder follows (evidence.py r470-*), by section
# and version; every other decoded Kepler section gets a note that its rule is R580's and unchecked against R470.
R470 = {("voltage_map", 0x20): "r470-vmap20", ("thermal", None): "r470-thermal", ("perf_test_spec", None): "r470-pts",
        ("boost", 0x11): "r470-boost", ("cstep", 0x10): "r470-cstep", ("voltage", 0x50): "r470-vdt50",
        ("power_policy", 0x20): "r470-pp20", ("power_sensors", None): "r470-none",
        ("pstate", 0x40): "r470-pstate40", ("virtual_pstate", 0x10): "r470-vp10", ("power_sensors", 0x10): "r470-psens10",
        ("power_sensors", 0x20): "r470-psens20", ("power_policy", 0x10): "r470-pp10", ("thermal_cooler", 0x10): "r470-cooler"}
R470[("memory", None)] = "r470-memory"

def kepler(out):
    for name, s in out.items():
        # board_xref is an inference cross-reference (no reader to compare), not a table rule
        if name in ("bit", "display", "inforom", "board_xref") or not isinstance(s, dict) or s.get("status") in ("absent", None):
            continue
        key = R470.get((name, s.get("version"))) or R470.get((name, None))
        if key and key not in s["evidence"]:
            s["evidence"] = s["evidence"] + [key]
        if key in (None, "r470-none"):
            s["r470_note"] = "Kepler image: this rule comes from R580 / nvdriver and is not checked against R470"
    return out

def gpio_section(b, base):
    """The DCB GPIO table (0.5.0 board stream): the pointer from the DCB 4.x header (16-bit, or 32-bit in DCB 4.3)."""
    from container import u16
    from evidence import section
    d = u16(b, base + 0x36)
    if not d:
        return section("absent", ["gpio"], reason="no DCB pointer at image +0x36")
    h, why = dcb43.header(b, base + d)
    if h is None:
        return section("absent", ["gpio"], reason="no DCB 4.x header: " + why)
    return gpio.gpio(b, base, h["gpio_ptr"])

def decode(b, base, exp, bitdir, family):
    out = {}
    toks = bit.decode_tokens(b, base, bitdir) if bitdir else {}
    out["bit"] = toks
    out["clock_domains"] = clocks(b, base, exp, toks)
    out["clock_programming"] = clock_programming(b, base, exp, toks, out["clock_domains"])
    out["pll_info"] = pll_info(b, base, exp, toks)
    out["fll_table"] = fll_table(b, base, exp, bitdir)
    out["voltage_sensors"] = table_of_bit_c(b, base, exp, bitdir, 0x14, "voltage sensor table", clk.voltage_sensors)
    out["frequency_controllers"] = table_of_bit_c(b, base, exp, bitdir, 0x18, "frequency controller table",
                                                  lambda b, a: clk.frequency_controllers(b, a, out["clock_domains"]))
    out["noise_aware_pll"] = noise_aware_pll(b, base, exp, toks)
    out["virtual_straps"] = boardext.virtual_straps(b, base, exp, toks.get("V"))
    out["dp_info"] = boardext.dp_info(b, base, exp, toks.get("d"))
    ctx = {"family": family, "base": base, "clock_domains": out["clock_domains"], "out": out,
           "interpretation": os.environ.get("VBIOSLAB_PSTATE40_INTERPRETATION", "r580-178.04")}
    P = toks.get("P")
    pf = P["fields"] if P and P["status"] == "decoded" else {}
    for name, field, dec, key in TABLES:
        ptr = pf.get(field)
        if not ptr:
            out[name] = section("absent", [key],
                                reason="no BIT 'P' token" if not P else "no %s in 'P' version %s" % (field, P.get("version")))
            continue
        a = base + resolve(ptr, exp)
        out[name] = dec(b, a, ctx)
        out[name]["rel"] = a - base
        out[name]["evidence"] = [key] + [k for k in out[name]["evidence"] if k != key]
    out["display"] = display.dcb(b, base)
    out["memory"] = memory.decode(b, base, exp, (bitdir or {}).get("tokens"), P)
    out["gpio"] = gpio_section(b, base)
    out["board_xref"] = dcb43.xref(out["display"], out["gpio"], catalogue.generation_of(family))
    out["init_scripts"] = initscript.scripts(b, base, exp, bitdir)
    if catalogue.generation_of(family) == "Kepler":
        k470.annotate(out, b, base, exp)
        kepler(out)
    pwrtables.rail_window(out["voltage_policy"], out["voltage_map"])
    if out["lpwr_index"]["status"] == "decoded":
        out["lpwr_index"]["by_pstate"] = lowpower.of_pstates(out.get("pstate"), out)
    out["clock_ranges"] = clockrange.ranges(out, catalogue.generation_of(family))
    generation = catalogue.generation_of(family)
    added = pwrpolicy.added_by_stock(out.get("power_policy") or {}, ((out.get("bit") or {}).get("i") or {}).get("fields") or {})
    if added:
        out["power_policy"]["added_by_stock"] = added
        out["power_policy"]["evidence"] = out["power_policy"]["evidence"] + ["pp-added"]
    scripts = initscript.registers_in(b, base, exp, bitdir, len(b))["records"] if bitdir and generation in limits.PROTECTED else ()
    out["limits"] = limits.limits(out, scripts, generation)
    out["memory_clocks"] = memclock.memory_clocks(out, generation)
    out["power_sensing"] = power_counter.power_sensing(out, generation)
    out["power_sensing"].update(board_power.summary(out, generation, family))
    out["power_sensing"]["evidence"] = out["power_sensing"]["evidence"] + ["board-power-shown"]
    return out

def with_inforom(out, b, base, images):
    out["inforom"] = dict(inforom(b, base, images), evidence=["isbn", "isbn-translation"])
    return out
