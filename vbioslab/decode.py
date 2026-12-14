"""All semantic decoders for one image: BIT tokens, tables behind BIT 'P', DCB/CCB, InfoROM location."""
import bit, display, tables, perf, power, catalogue, clocks as clk
import kepler as k470
import memory
from container import inforom, resolve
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
                                              None: lambda b, a, c: tables.pstate40(b, a, c["family"])}), "bit-P"),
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
)
NOT_DECODED = {
    "Memory tables: unknown fields; the board's strap": "memory.py keeps fields without a public name raw; the "
        "strap that selects a configuration is a hardware value, not in the file (profile --strap N)",
    "Voltage Device 5.0 entries and non-PWM modes": "no layout established (#1416 reads the header only)",
    "P+0x70 voltage policy, P+0x3c power topology, P+0x40 power leakage, P+0x48 thermal channel": "established only "
        "on GV100 from one board's capture (master gv100_pmu_tables) or in #1313; not decoded",
    "VFE (P+0x20 0x3X) units: output-range, coefficient, criteria and fuse scale encodings": "stock copies the dwords "
        "raw; no source establishes the number format (clocks.vfe keeps them raw)",
    "Clock Programming: the meaning of PLL byte +3, flag bit 7, V/F byte 1, the FLL dwords; which of the two stock "
        "0x10 readers runs": "positions only (clocks.clock_programming)",
    "P-state 5.0 base bytes, header +6 and +8; vP-state 2.x clock bits 14..27 (copied by stock) and 28..31; vP-state "
        "0x21": "not established (no stock P-state 5.0 reader read; 0x21 reader _nv013054rm not read)",
    "Boost / CSTEP on Pascal and later, other versions than 0x11 / 0x10": "not established",
    "Power Policy 0x4X": "stock has a separate parser (_nv013041rm), not derived",
    "Voltage Device Table 0x50 mode 1 GPIO pins (entry bytes 0, 1)": "R470 looks the GPIO up from them; meaning not derived",
    "Power Sensors version 0x20 sensor bytes 13 and on, header bytes 4 and on": "not established (R470 reads INA3221 "
        "words at +13, +17, +19 on Kepler; meanings not derived)",
    "Thermal tables of Pascal and later (BIT 'P' +0x10 is zero)": "not established",
    "DCB GPIO table, init scripts": "read through envytools only (envytools command)",
    "DCB 4.3 header": "32-bit header fields; not implemented",
    "BIT 'M' version 3": "stock needs 33 bytes; layout not derived (no image Fermi to Volta has it)",
    "InfoROM contents (JFFS objects)": "location only",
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
        if name in ("bit", "display", "inforom") or not isinstance(s, dict) or s.get("status") in ("absent", None):
            continue
        key = R470.get((name, s.get("version"))) or R470.get((name, None))
        if key and key not in s["evidence"]:
            s["evidence"] = s["evidence"] + [key]
        if key in (None, "r470-none"):
            s["r470_note"] = "Kepler image: this rule comes from R580 / nvdriver and is not checked against R470"
    return out

def decode(b, base, exp, bitdir, family):
    out = {}
    toks = bit.decode_tokens(b, base, bitdir) if bitdir else {}
    out["bit"] = toks
    out["clock_domains"] = clocks(b, base, exp, toks)
    out["clock_programming"] = clock_programming(b, base, exp, toks, out["clock_domains"])
    ctx = {"family": family, "base": base, "clock_domains": out["clock_domains"]}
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
    if catalogue.generation_of(family) == "Kepler":
        k470.annotate(out, b, base, exp)
        kepler(out)
    return out

def with_inforom(out, b, base, images):
    out["inforom"] = dict(inforom(b, base, images), evidence=["isbn", "isbn-translation"])
    return out
