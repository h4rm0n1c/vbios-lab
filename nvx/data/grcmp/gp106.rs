//! gp106_gr_init::init (#2482): library code over the Io trait. Its register list from the netlist is stock's own block.
//! chip: GP102
//! list: 8-317
//! set: 409604 6
use nv_rs_core::gpu::{gp106_gr_init as code, gr_golden::Io};
struct Regs(Card);
impl Io for Regs {
    fn read32(&mut self, reg: u32) -> u32 { self.0.get(reg) }
    fn write32(&mut self, reg: u32, value: u32) { self.0.put(reg, value) }
    fn delay_us(&mut self, _: u32) {}
}
fn main() {
    let card = Card::load();
    let list = card.list.clone();
    eprintln!("{:x?}", code::init(&mut Regs(card), &list).map(|t| t.tpcs));
}
