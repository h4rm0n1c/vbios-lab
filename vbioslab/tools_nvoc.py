"""MCP tools for stock NVIDIA object construction (NVOC)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nvoc  # noqa: E402


def stock_nvoc_class(class_id):
    """Static descriptor and constructor metadata for a known GPU child class."""
    if isinstance(class_id, str) and (class_id.startswith("GPU+") or class_id.startswith("gpu+")):
        return {"gpu_offset": class_id.split("+", 1)[1], "classes": nvoc.classes_at_offset(class_id.split("+", 1)[1]),
                "evidence": "static first-open-spine NVOC inventory [I]"}
    return nvoc.class_info(class_id)


def stock_gpu_children(tags=None):
    """Execute stock GPU HAL child-list functions and return present classes per tag."""
    return nvoc.gpu_children(tags)


def stock_gpu_hal_slot(slot, tags=None):
    """Execute the stock GPU HAL binder and resolve a GPU object function slot."""
    return nvoc.gpu_hal_slot(slot, tags)


def stock_nvoc_vtable_slot(class_id, slot):
    """Look up a recorded class engine-stage method slot in the GV100 spine."""
    return nvoc.class_vtable_slot(class_id, slot)


S = {"type": "string"}
TOOLS = {
    "stock_nvoc_class": (stock_nvoc_class,
        "Stock 580.178.04 NVOC class metadata by id/name, or reverse lookup GPU+offset (for example GPU+0x2058).",
        {"class_id": S}, ["class_id"]),
    "stock_gpu_children": (stock_gpu_children,
        "Execute stock 580.178.04 GPU HAL slot +0x2e0 per chip tag and return its child-presence list (class IDs, names where known, instance counts, and stock class descriptor addresses). Requires the configured stock object and Unicorn Python.",
        {"tags": {"type": "array", "items": S}}, []),
    "stock_gpu_hal_slot": (stock_gpu_hal_slot,
        "Execute the stock GPU HAL binder for each chip tag and resolve the GPU object's function at an aligned byte offset such as 0x2e0. Requires the configured stock object and Unicorn Python.",
        {"slot": {"type": ["integer", "string"]}, "tags": {"type": "array", "items": S}}, ["slot"]),
    "stock_nvoc_vtable_slot": (stock_nvoc_vtable_slot,
        "Resolve a class's recorded engine-stage wrapper/body at a byte offset in the GV100 580.178.04 NVOC metadata. This inventory covers stage methods only; an empty match means that slot is not recorded.",
        {"class_id": S, "slot": {"type": ["integer", "string"]}}, ["class_id", "slot"]),
}
