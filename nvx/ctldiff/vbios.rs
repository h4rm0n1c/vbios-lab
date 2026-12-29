/// Gives the node the facts that `activate_legacy_runtime` reads from the PROM (kernel/rmapi_node.rs), from an image file.
fn zz_activate_vbios(node: &mut Node, file: &[u8]) {
    use super::nvml_ctrl as nc;
    // The driver reads the expansion ROM from the PROM: the file's IFR prefix is not part of it.
    let start = file.windows(2).position(|w| w == [0x55, 0xaa]).unwrap_or(0);
    let image = &file[start..];
    const PROM_BASE: u64 = 0x30_0000;
    let rd = |addr: u64| -> u32 {
        let off = addr.wrapping_sub(PROM_BASE) as usize;
        let mut word = [0u8; 4];
        for (i, byte) in word.iter_mut().enumerate() {
            if let Some(b) = image.get(off + i) {
                *byte = *b;
            }
        }
        u32::from_le_bytes(word)
    };
    let try_rd = |addr: u64| Some(rd(addr));
    let Some(gpu_id) = node.gpus.gpu_id_of_minor(0) else {
        return;
    };
    let Some(facts) = node.gpus.facts_mut(gpu_id) else {
        return;
    };
    if let Some(subsystem) = file.get(start + 0x54..start + 0x58) {
        facts.pci_subsystem_id =
            u32::from_le_bytes([subsystem[0], subsystem[1], subsystem[2], subsystem[3]]);
    }
    // A record from an earlier activation must not survive a failed read.
    facts.perf_test_spec = None;
    facts.vbios_fan_cooler_built = None;
    facts.volt_legacy_block = None;
    let mut vbios_pwr_limits = None;
    let bios = nc::read_prom_bios_version(rd);
    if bios.is_some() {
        facts.vbios_clocks = nc::read_prom_vbios_clocks(rd);
        facts.perf_test_spec = nc::read_prom_perf_test_spec(rd);
        facts.vbios_ecc_capable = nc::read_prom_vbios_ecc_capable(rd);
        let mut thermal = nc::VbiosThermalDevice::EMPTY;
        nc::reset_vbios_thermal_device(&mut thermal);
        if nc::read_prom_vbios_thermal_device_into(rd, &mut thermal) {
            facts.vbios_thermal_device = Some(Box::leak(Box::new(thermal)));
        }
        facts.vbios_volt_pwm = nc::read_prom_vbios_volt_pwm_v50(rd);
        facts.vbios_volt3x_built = nc::read_prom_vbios_volt3x_built(rd);
        facts.vbios_fan_cooler_built = nc::read_prom_vbios_fan_cooler_built(rd);
        vbios_pwr_limits = nc::read_prom_vbios_pwr_limits(rd);
        facts.vbios_ina3221 = nc::read_prom_vbios_ina3221(rd);
    } else {
        facts.vbios_clocks = nc::read_prom_vbios_clocks(rd);
        facts.vbios_ecc_capable = nc::read_prom_vbios_ecc_capable(rd);
        facts.vbios_volt_pwm = nc::read_prom_vbios_volt_pwm_v50(rd);
        facts.vbios_volt3x_built = nc::read_prom_vbios_volt3x_built(rd);
        facts.vbios_fan_cooler_built = nc::read_prom_vbios_fan_cooler_built(rd);
        vbios_pwr_limits = nc::read_prom_vbios_pwr_limits(rd);
        facts.vbios_ina3221 = nc::read_prom_vbios_ina3221(rd);
    }
    if facts.vbios_volt3x_built == Some(false) && facts.volt_legacy_block.is_none() {
        facts.volt_legacy_block = nc::read_prom_volt_legacy_block(try_rd, try_rd);
    }
    match vbios_pwr_limits {
        Some(limits) => facts.set_vbios_pwr_limits(limits),
        None => facts.clear_vbios_pwr_limits(),
    }
    facts.vbios_chip_sku = nc::read_prom_chip_sku(&rd).unwrap_or([0; 4]);
    if let Some((version, oem)) = bios {
        facts.bios_version = version;
        facts.bios_oem_version = oem;
    }
    facts.bios_version_read = true;
}
