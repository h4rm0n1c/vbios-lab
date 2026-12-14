"""All semantic decoders for one image: BIT tokens, tables behind BIT 'P', DCB/CCB, InfoROM location."""
import bit, display, tables
from container import inforom, resolve
from evidence import section

TABLES = (  # name, 'P' field, decoder, evidence of the pointer
    ("pstate", "perf_table_ptr", "pstate40", "bit-P"), ("thermal", "thermal_table_ptr", "thermal", "bit-P"),
    ("voltage_map", "voltage_map_table_ptr", "vmap20", "bit-P-vmap"),
    ("virtual_pstate", "virtual_pstate_table_ptr", "vpstate10", "bit-P-vpstate"),
    ("power_policy", "power_policy_table_ptr", "power_policy", "bit-P-power"),
    ("perf_test_spec", "perf_test_spec_table_ptr", "perf_test_spec", "bit-P-pts"),
    ("factory_oc", "factory_oc_table_ptr", "factory_oc", "foc"),
)
NOT_DECODED = {
    "P+0x04 memory clock / timing tables": "no layout established in nvdriver",
    "P+0x0c voltage table": "no layout established in nvdriver",
    "P+0x28 power sensors table": "pointer only (#1414); no table layout established",
    "P+0x34 cstep / P+0x30 boost tables": "no layout established in nvdriver",
    "P-state Table 5.0 (Pascal and later)": "outside this pass (Maxwell 4.0 only)",
    "Virtual P-state Table 2.0": "outside this pass",
    "Voltage map 0x10": "no layout established",
    "Power Policy 0x4X": "stock has a separate parser (_nv013041rm), not derived",
    "Clock Domains tables behind 'C'": "not derived",
    "DCB GPIO table, init scripts, I2C devices": "read through envytools only (envytools command)",
    "DCB 4.3 header": "32-bit header fields; not implemented",
    "BIT 'M' versions 1 and 3": "other formats, not derived",
    "InfoROM contents (JFFS objects)": "location only",
}

def decode(b, base, exp, bitdir, family):
    out = {}
    toks = bit.decode_tokens(b, base, bitdir) if bitdir else {}
    out["bit"] = toks
    P = toks.get("P")
    pf = P["fields"] if P and P["status"] == "decoded" else {}
    for name, field, fn, key in TABLES:
        ptr = pf.get(field)
        if not ptr:
            out[name] = section("absent", [key],
                                reason="no BIT 'P' token" if not P else "no %s in 'P' version %s" % (field, P.get("version")))
            continue
        a = base + resolve(ptr, exp)
        dec = getattr(tables, fn)
        out[name] = dec(b, a, family) if fn == "pstate40" else dec(b, a)
        out[name]["rel"] = a - base
        out[name]["evidence"] = [key] + out[name]["evidence"]
    out["display"] = display.dcb(b, base)
    return out

def with_inforom(out, b, base, images):
    out["inforom"] = dict(inforom(b, base, images), evidence=["isbn", "isbn-translation"])
    return out
