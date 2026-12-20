"""stock_hal fields= must not call a bound function-pointer slot "not written" (fresh consumer review, defect 1:
ClockManager 0x120 -> _nv020015rm was reported 'not written by the executed binders' while slot=0x120 found it)."""
import os, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vbioslab"))
import stockhal

CONFIGURED = bool(stockhal.configured().get("stock_object")) and bool(stockhal.configured().get("unicorn_python"))


@unittest.skipUnless(CONFIGURED, "stock object and Unicorn Python not configured")
class FieldsSlotTests(unittest.TestCase):
    def test_bound_slot_is_reported_as_a_function_pointer(self):
        import mcp_server
        try:
            r = mcp_server.t_stock_hal(object="ClockManager", fields=["0x110", "0x120", "0x7c8", "0x7d0"],
                                       compact=True, tags=["GM107"])
        except (RuntimeError, OSError) as e:
            self.skipTest(f"stock HAL run not available here: {e}")
        f = {x["offset"]: x for x in r["tags"]["GM107"]["fields"]}
        self.assertEqual(f["0x120"]["function_pointers"], [{"slot": "0x120", "function": "_nv020015rm"}])
        self.assertIn("function-pointer slot", f["0x7c8"]["evidence"])
        for off in ("0x110", "0x7d0"):
            self.assertNotIn("function_pointers", f[off])
            self.assertIn("not what the object holds", f[off]["evidence"])
        slot = mcp_server.t_stock_hal(object="ClockManager", slot="0x120", tags=["GM107"])
        self.assertEqual(slot["tags"]["GM107"], "_nv020015rm")


if __name__ == "__main__":
    unittest.main()
