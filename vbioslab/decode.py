"""All semantic decoders for one image: BIT tokens, tables behind BIT 'P', DCB/CCB, InfoROM location."""
import bit, display, tables, perf, power, catalogue
import gpio, therm, pwrtables, initscript, dcb43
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
    ("pstate", "perf_table_ptr", _by_version({0x50: lambda b, a, c: perf.pstate50(b, a, c["clock_domains"]),
                                              None: lambda b, a, c: tables.pstate40(b, a, c["family"])}), "bit-P"),
    ("thermal", "thermal_table_ptr", lambda b, a, c: tables.thermal(b, a), "bit-P"),
    ("voltage_map", "voltage_map_table_ptr", _by_version({0x30: lambda b, a, c: power.vfe30(b, a),
                                                          0x10: lambda b, a, c: power.vmap10(b, a),
                                                          None: lambda b, a, c: tables.vmap20(b, a)}), "bit-P-vmap"),
    ("virtual_pstate", "virtual_pstate_table_ptr", _by_version({
        0x20: lambda b, a, c: perf.vpstate2x(b, a, c["clock_domains"]), 0x21: lambda b, a, c: perf.vpstate2x(b, a, c["clock_domains"]),
        None: lambda b, a, c: tables.vpstate10(b, a)}), "bit-P-vpstate"),
    ("power_policy", "power_policy_table_ptr", lambda b, a, c: tables.power_policy(b, a), "bit-P-power"),
    ("perf_test_spec", "perf_test_spec_table_ptr", lambda b, a, c: tables.perf_test_spec(b, a), "bit-P-pts"),
    ("factory_oc", "factory_oc_table_ptr", lambda b, a, c: perf.factory_oc_semantics(tables.factory_oc(b, a), c["clock_domains"]), "foc"),
    ("voltage", "voltage_table_ptr", lambda b, a, c: power.vdt50(b, a), "bit-P"),
    ("voltage_device", "voltage_device_table_ptr", lambda b, a, c: power.voltage_device(b, a), "bit-P-public"),
    ("voltage_rail", "voltage_rail_table_ptr", lambda b, a, c: power.voltage_rail(b, a), "bit-P-public"),
    ("power_sensors", "power_sensors_table_ptr", lambda b, a, c: power.power_sensors(b, a, c["base"]), "bit-P-power"),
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
)
NOT_DECODED = {
    "P+0x04 / +0x08 memory timing tables, BIT 'M' memory tables": "no nvdriver reader (master or PR); envytools "
        "layouts only, and the strap translation that selects an entry is not established",
    "Voltage Device 5.0 entries and non-PWM modes": "no layout established (#1416 reads the header only)",
    "VFE (P+0x20 0x30) variable and equation parameters": "positional in #332; names and units not established",
    "Clock Programming table ('C' v2 dword 3)": "only the GP107 shape in #530, whose zero check fails on a P40",
    "P-state 5.0 base bytes, header +6 and +8; vP-state 2.x bytes 9, 10, 12 and on; the second clock field":
        "not established",
    "Boost / CSTEP on Pascal and later, other versions than 0x11 / 0x10": "not established",
    "Power Policy 0x4X": "stock has a separate parser (_nv013041rm), not derived",
    "Power Sensors version 0x10, sensor bytes 13 and on, header bytes 4 and on": "not established",
    "BIT 'M' versions 1 and 3": "other formats, not derived",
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
    out = perf.clock_domains(b, a)
    out["rel"], out["evidence"] = a - base, ["bit-C"] + out["evidence"]
    return out

# Kepler: sections whose R470 reader matches the R580 reader the decoder follows (evidence.py r470-*), by section
# and version; every other decoded Kepler section gets a note that its rule is R580's and unchecked against R470.
R470 = {("voltage_map", 0x20): "r470-vmap20", ("thermal", None): "r470-thermal", ("perf_test_spec", None): "r470-pts",
        ("boost", 0x11): "r470-boost", ("cstep", 0x10): "r470-cstep", ("voltage", 0x50): "r470-vdt50",
        ("power_policy", 0x20): "r470-pp20", ("power_sensors", None): "r470-none"}

def kepler(out):
    for name, s in out.items():
        if name in ("bit", "display", "inforom") or not isinstance(s, dict) or s.get("status") in ("absent", None):
            continue
        key = R470.get((name, s.get("version"))) or R470.get((name, None))
        if key:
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
    ctx = {"family": family, "base": base, "clock_domains": out["clock_domains"], "out": out}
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
    out["gpio"] = gpio_section(b, base)
    out["board_xref"] = dcb43.xref(out["display"], out["gpio"])
    out["init_scripts"] = initscript.scripts(b, base, exp, bitdir)
    if catalogue.generation_of(family) == "Kepler":
        kepler(out)
    return out

def with_inforom(out, b, base, images):
    out["inforom"] = dict(inforom(b, base, images), evidence=["isbn", "isbn-translation"])
    return out
