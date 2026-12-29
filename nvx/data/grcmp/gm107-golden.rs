//! create_golden_diag_gm107 (master, #645, #1822, #1623): library code over the Io trait. The lists come from the netlist of stock (--fw).
//! chip: GM107
//! rows: 8343-11605
//! 400700, 000200, 409b00: graphics is enabled and idle. The buffer addresses are those of stock's run (rows 8796-8809), so that only real differences show.
//! set: 400700 0
//! set: 200 fc35f16d
//! set: 409b00 0
//! 409800: the harness answers as FECS does [O]: 10 for a bind (3), 1 for a save (9, and 5 for the branch's own unload)
use nv_rs_core::gpu::{firmware_pack::Pack, firmware_unpack as unpack, gr_golden::{self as code, Io}, gr_netlist};
struct Regs(Card);
impl Io for Regs {
    fn read32(&mut self, reg: u32) -> u32 { self.0.get(reg) }
    fn write32(&mut self, reg: u32, value: u32) {
        self.0.put(reg, value);
        if reg == 0x40_9504 { self.0.now.insert(0x40_9800, if value == 3 { 0x10 } else { 1 }); }
    }
    fn delay_us(&mut self, _: u32) {}
}
fn main() {
    let file = std::fs::read(std::env::var("NVX_FW").unwrap()).expect("--fw: gm20x.fw");
    let pack = Pack::parse(&file).expect("firmware file");
    let rec = pack.descriptor(0x114_7e08).expect("netlist 0x1147e08");
    let mut decoded = vec![0u8; rec.header.decoded_size as usize];
    let mut ws: Box<unpack::Workspace> = unsafe { Box::from_raw(std::alloc::alloc_zeroed(std::alloc::Layout::new::<unpack::Workspace>()).cast()) };
    let max = decoded.len();
    unpack::unpack(rec.header, rec.stored, &mut decoded, &mut ws, unpack::Limits { max_output: max, max_blocks: 4096, max_symbols: 1 << 24 }).expect("netlist");
    let list = gr_netlist::Netlist::parse(&decoded, gr_netlist::Limits { max_bytes: max, max_regions: 256 }).expect("netlist regions");
    let part = |n| list.get(n).expect("region").bytes;
    let mut counts = [0u8; 32];
    counts[0] = 5;
    let regions = code::GoldenRegions { sw_bundle_init: part(4), sw_ctx_load: part(5), sw_method_init: part(7), sw_veid_bundle_init: &[],
        gpc_tpc_counts: counts, gpc_count: 1, tpc_count: 5 };
    let buffers = code::GlobalCtxBuffers { bundle_cb_va: 0x1_0001_d000, bundle_cb_size: 0x3000, pagepool_va: 0x1_000a_0000,
        attrib_cb_va: 0x1_0020_0000, attrib_cb_size: 0 };
    let out = code::create_golden_diag_gm107(&mut Regs(Card::load()), 0x7f70_e000, &regions, &buffers);
    eprintln!("{out:x?}");
}
