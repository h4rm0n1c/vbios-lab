"""Shared helpers: public table names and the table-extent rule."""
NAMES = {  # names envytools nvbios prints for BIT 'P' version 2 pointers (public layout, not stock-derived)
    "0x00": "PERFORMANCE", "0x04": "MEMORY TIMINGS MAPPING", "0x08": "MEMORY TIMINGS", "0x0c": "VOLTAGE", "0x10": "THERMAL",
    "0x14": "THERMAL DEVICES", "0x20": "VOLT MAPPING", "0x24": "VENTURA", "0x28": "POWER SENSE", "0x2c": "POWER BUDGET",
    "0x30": "BOOST", "0x34": "CSTEP", "0x38": "POWER BASE CLOCK (virtual P-state)", "0x3c": "POWER TOPOLOGY", "0x40": "POWER LEAKAGE",
    "0x44": "PERF TEST SPEC", "0x48": "THERMAL CHANNEL", "0x4c": "THERMAL ADJUSTMENT", "0x50": "THERMAL POLICY",
    "0x54": "PSTATE MEMORY CLK FREQ", "0x58": "FAN COOLERS", "0x5c": "POWER FAN_MGMT", "0x60": "DI/DT", "0x64": "FAN TEST"}
_cache = {}
def window(r, off):
    """Bytes from the table pointer to the next referenced structure (any BIT token data or 'P' table
    pointer above it). An upper bound of the table: it can include padding, never a named neighbour."""
    t = r["observed"]["P"]["tables"].get(off)
    if not t: return None
    b = _cache.get(r["path"]) or _cache.setdefault(r["path"], open(r["path"], "rb").read())
    starts = [v["ptr"] for v in r["observed"]["P"]["tables"].values()] + [k["ptr"] for k in r["bit"]["tokens"]]
    nxt = min((p for p in starts if p > t["ptr"]), default=t["ptr"] + 256)
    return b[r["prefix_bytes"] + t["ptr"]:r["prefix_bytes"] + nxt]

def _records(path):
    """Records of an inventory file (schema vbios-lab/inventory/1, or a bare list from older runs)."""
    import json
    data = json.load(open(path))
    return data["records"] if isinstance(data, dict) else data
