"""MCP tools for stock NVIDIA object construction (NVOC)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvoc  # noqa: E402
import stockhal  # noqa: E402


def stock_nvoc_class(class_id):
    """Static descriptor and constructor metadata for a known GPU child class."""
    if isinstance(class_id, str) and (class_id.startswith("GPU+") or class_id.startswith("gpu+")):
        return {"gpu_offset": class_id.split("+", 1)[1], "classes": nvoc.classes_at_offset(class_id.split("+", 1)[1]),
                "evidence": "static first-open-spine NVOC inventory [I]"}
    return nvoc.class_info(class_id)


GPU_BINDER, GPU_FORM = "_nv005978rm", "obj_gpu"   # what nvoc runs for both GPU tools
CHILDREN_LIMIT, CHILDREN_MAX = 100, 1000


def _gpu_form():
    """Call-form provenance of the GPU HAL binder, labelled as stock_hal labels the same binder."""
    status = stockhal.form_status(GPU_BINDER) or "unrecorded"
    return {"binder": GPU_BINDER, "form": GPU_FORM, "form_status": status,
            "form_basis": stockhal.form_basis(GPU_BINDER)}


def _paging_int(name, value, default, low, high):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) and not (isinstance(value, str) and value.strip().isdigit()):
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    value = int(value)
    if not low <= value <= high:
        raise ValueError(f"{name} must be from {low} to {high}, not {value}")
    return value


def stock_gpu_children(tags=None, offset=None, limit=None):
    """Execute stock GPU HAL child-list functions; one row per (tag, child), paged."""
    data = nvoc.gpu_children(tags)
    per_tag, rows = {}, []
    for tag, rec in data["tags"].items():
        per_tag[tag] = {"chip_index": rec.get("chip_index"), "gpu_hal_slot": rec.get("gpu_hal_slot"),
                        "gpu_hal_function": rec.get("gpu_hal_function"), "count": rec.get("count")}
        rows.extend({"tag": tag, **child} for child in rec.get("children", []))
    total = len(rows)
    start = _paging_int("offset", offset, 0, 0, max(total, 0))
    size = _paging_int("limit", limit, CHILDREN_LIMIT, 1, CHILDREN_MAX)
    page = rows[start:start + size]
    form = _gpu_form()
    out = {"object_sha256": data.get("object_sha256"), "tags": per_tag,
           "evidence_status": "found" if total else "not_found",
           "total_rows": total, "offset": start, "limit": size, "returned": len(page),
           "next_offset": start + len(page) if start + len(page) < total else None,
           "rows": page, **form,
           "evidence": stockhal.executed_evidence(form["form_status"],
                                                  "stock GPU HAL binder _nv005978rm and the child-list function at "
                                                  "GPU slot +0x2e0")}
    if not total:
        out["scope"] = "child lists returned by GPU slot +0x2e0 on the selected tags"
    empty = [tag for tag, rec in per_tag.items() if not rec["count"]]
    if empty:
        out["tags_without_children"] = empty
    return out


def stock_gpu_hal_slot(slot, tags=None):
    """Execute the stock GPU HAL binder and resolve a GPU object function slot."""
    data = nvoc.gpu_hal_slot(slot, tags)
    for tag, row in data["tags"].items():
        if row.get("function") is None:
            row["evidence_status"] = "not_found"
            row["scope"] = ("slot holds zero after the GPU HAL binder ran on this chip" if row.get("address") is None
                            else "slot holds a value that is not a stock function start")
    form = _gpu_form()
    data.update(form)
    data["evidence_status"] = "found" if any(r.get("function") for r in data["tags"].values()) else "not_found"
    data["evidence"] = stockhal.executed_evidence(form["form_status"], "stock GPU HAL binder _nv005978rm")
    return data


def stock_nvoc_vtable_slot(class_id, slot):
    """Look up a recorded class engine-stage method slot in the GV100 spine."""
    return nvoc.class_vtable_slot(class_id, slot)


S = {"type": "string"}
TOOLS = {
    "stock_nvoc_class": (stock_nvoc_class,
        "Stock 580.178.04 NVOC class metadata by id/name, or reverse lookup GPU+offset (for example GPU+0x2058).",
        {"class_id": S}, ["class_id"]),
    "stock_gpu_children": (stock_gpu_children,
        "Execute stock 580.178.04 GPU HAL slot +0x2e0 per chip tag and return its child-presence list: per-tag summary plus one row per (tag, child) with class ID, name where known, instance count and stock class descriptor address, paged (`offset`, `limit` default 100, max 1000; `next_offset`). Carries the GPU binder's form_status; [D] only on a verified form, else [I]. Requires the configured stock object and Unicorn Python.",
        {"tags": {"type": "array", "items": S}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, []),
    "stock_gpu_hal_slot": (stock_gpu_hal_slot,
        "Execute the stock GPU HAL binder for each chip tag and resolve the GPU object's function at an aligned byte offset such as 0x2e0. Carries the binder's form_status, labelled as stock_hal labels it ([D] only on a verified form, else [I]). Requires the configured stock object and Unicorn Python.",
        {"slot": {"type": ["integer", "string"]}, "tags": {"type": "array", "items": S}}, ["slot"]),
    "stock_nvoc_vtable_slot": (stock_nvoc_vtable_slot,
        "Resolve a class's recorded engine-stage wrapper/body at a byte offset in the GV100 580.178.04 NVOC metadata. This inventory covers stage methods only; an empty match means that slot is not recorded.",
        {"class_id": S, "slot": {"type": ["integer", "string"]}}, ["class_id", "slot"]),
}
