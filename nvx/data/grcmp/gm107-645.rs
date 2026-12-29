//! boot_gm107_gr_nonsecure (#645): kernel code. Only the register type, the allocator and the delay are replaced.
//! chip: GM107
//! rows: 1-8342
//! 41a620: 14 KiB of GPCCS code memory as SAFry76 read it on a Tesla M10 (#1822). 2004: a GM107 has 2 PBDMAs.
//! item: src/nvidia/kernel/adapter_start.rs GM107_NETLIST_DESCRIPTOR GM107_NETLIST_MAX_BYTES Gm107NetlistScratch Gm107NetlistAlloc
//! item: src/nvidia/kernel/adapter_start.rs Gm107BootQuarantine load_gm107_falcon_dmem_imem boot_gm107_gr_nonsecure
//! item: src/nvidia/kernel/adapter_start.rs cleanup_gm107_boot_failure halt_gm107_gr_engines restore_gm107_pmc_enable
//! set: 41a620 38
//! set: 2004 2
//! reply: 409800 1 1 1 1a900
pub mod rmapi_engine { pub struct Gm107QuarantineReq { pub need_pgraph_reset: bool, pub need_pfifo_ce_mask: u32 } }
pub struct LockedGpuRegisters(Card);
impl LockedGpuRegisters {
    pub fn read(&mut self, reg: u32) -> Result<u32, i32> { Ok(self.0.get(reg)) }
    pub fn write(&mut self, reg: u32, value: u32) -> Result<(), i32> { self.0.put(reg, value); Ok(()) }
}
unsafe fn nv_rs_os_busy_us(_: u32) {}
#[unsafe(no_mangle)]
extern "C" fn nv_rs_clock_store_alloc(bytes: usize) -> *mut core::ffi::c_void { Box::leak(vec![0u64; bytes.div_ceil(8) + 1].into_boxed_slice()).as_mut_ptr().cast() }
#[unsafe(no_mangle)]
extern "C" fn nv_rs_clock_store_free(_: *mut core::ffi::c_void) -> i32 { 0 }
/*ITEMS*/
fn main() {
    let file = std::fs::read(std::env::var("NVX_FW").unwrap()).expect("--fw: gm20x.fw made by the branch");
    let pack = nv_rs_core::gpu::firmware_pack::Pack::parse(&file).expect("firmware file");
    let r = boot_gm107_gr_nonsecure(&mut LockedGpuRegisters(Card::load()), &pack, &mut Gm107BootQuarantine::default());
    eprintln!("{:x?}", r.map(|(size, _)| size));
}
