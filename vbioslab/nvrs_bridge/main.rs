use nv_rs_core::gpu::{
    ga10x_gsp as gsp, gv100_pmu_tables as pmu, pmu_volt, rom_bit, rom_descriptors, rom_validate,
    thermal_vbios_table as thermal, vbios_devinit,
};
use std::{env, fs};

fn u16le(b: &[u8], a: usize) -> Option<u16> {
    Some(u16::from_le_bytes([*b.get(a)?, *b.get(a + 1)?]))
}
fn u32le(b: &[u8], a: usize) -> Option<u32> {
    Some(u32::from_le_bytes([
        *b.get(a)?,
        *b.get(a + 1)?,
        *b.get(a + 2)?,
        *b.get(a + 3)?,
    ]))
}
fn locate_voltage_device(rom: &[u8]) -> Option<usize> {
    let bit = rom_bit::locate(rom, 0).ok()?.offset as usize;
    let hs = *rom.get(bit + 8)? as usize;
    let es = *rom.get(bit + 9)? as usize;
    let n = *rom.get(bit + 10)? as usize;
    for i in 0..n {
        let t = bit.checked_add(hs)?.checked_add(i.checked_mul(es)?)?;
        if *rom.get(t)? == b'P' && *rom.get(t + 1)? == 2 {
            let pd = u16le(rom, t + 4)? as usize;
            let sz = u16le(rom, t + 2)? as usize;
            if sz < 0x70 {
                return None;
            }
            let ptr = u32le(rom, pd + 0x6c)? as usize;
            if ptr == 0 {
                return None;
            }
            return Some(ptr);
        }
    }
    None
}
fn devinit(rom: &[u8]) -> String {
    match vbios_devinit::parse_devinit_from_rom(rom) {
        Ok(d) => format!("{{\"status\":\"parsed\",\"ucode_rom_offset\":\"0x{:x}\",\"imem_phys_base\":\"0x{:x}\",\"imem_load_size\":\"0x{:x}\",\"imem_virt_base\":\"0x{:x}\",\"imem_sec_base\":\"0x{:x}\",\"imem_sec_size\":\"0x{:x}\",\"dmem_offset\":\"0x{:x}\",\"dmem_phys_base\":\"0x{:x}\",\"dmem_load_size\":\"0x{:x}\",\"boot_status_dmem_off\":{},\"tables_dmem_off\":\"0x{:x}\",\"tables_rom_off\":\"0x{:x}\",\"tables_size\":\"0x{:x}\",\"scripts_dmem_off\":\"0x{:x}\",\"scripts_rom_off\":\"0x{:x}\",\"scripts_size\":\"0x{:x}\"}}",d.ucode_rom_offset,d.imem_phys_base,d.imem_load_size,d.imem_virt_base,d.imem_sec_base,d.imem_sec_size,d.dmem_offset,d.dmem_phys_base,d.dmem_load_size,d.boot_status_dmem_off.map(|x|format!("\"0x{x:x}\"")).unwrap_or("null".into()),d.tables_dmem_off,d.tables_rom_off,d.tables_size,d.scripts_dmem_off,d.scripts_rom_off,d.scripts_size),
        Err(e) => format!("{{\"status\":\"error\",\"error\":\"{e:?}\"}}"),
    }
}
fn fwsec(rom: &[u8]) -> String {
    if let Ok(v) = gsp::find_fwsec_for_arch(rom, true) {
        if let Ok(d) = gsp::parse_fwsec_v2(rom, &v) {
            return format!(
                "{{\"status\":\"parsed\",\"descriptor_version\":2,\"descriptor_offset\":\"0x{:x}\",\"descriptor_size\":60,\"rom_code\":\"0x{:x}\",\"rom_data\":\"0x{:x}\",\"imem_size\":\"0x{:x}\",\"imem_phys_base\":\"0x{:x}\",\"imem_nonsecure_size\":\"0x{:x}\",\"imem_secure_base\":\"0x{:x}\",\"imem_secure_size\":\"0x{:x}\",\"dmem_phys_base\":\"0x{:x}\",\"dmem_size\":\"0x{:x}\",\"interface_offset\":\"0x{:x}\"}}",
                v.desc, d.rom_code, d.rom_data, d.imem_size, d.imem_ns_pa,
                d.imem_ns_size, d.imem_sec_pa, d.imem_sec_size, d.dmem_pa,
                d.dmem_size, d.interface
            );
        }
    }
    if let Ok(v) = gsp::find_fwsec_for_arch(rom, false) {
        if let Ok(d) = gsp::parse_fwsec(rom, &v) {
            return format!(
                "{{\"status\":\"parsed\",\"descriptor_version\":3,\"descriptor_offset\":\"0x{:x}\",\"descriptor_size\":\"0x{:x}\",\"rom_image\":\"0x{:x}\",\"rom_image_size\":\"0x{:x}\",\"signature_offset\":\"0x{:x}\",\"signature_count\":{},\"signature_size\":384,\"imem_base\":\"0x{:x}\",\"imem_size\":\"0x{:x}\",\"dmem_base\":\"0x{:x}\",\"dmem_size\":\"0x{:x}\",\"interface_offset\":\"0x{:x}\",\"boot_addr\":\"0x{:x}\"}}",
                v.desc, d.rom_image - v.desc, d.rom_image, d.rom_image_len,
                d.rom_sigs, d.ucode.sig_count, d.ucode.imem_base, d.ucode.imem_size,
                d.ucode.dmem_base, d.ucode.dmem_size, d.interface, d.ucode.boot_addr
            );
        }
    }
    "{\"status\":\"unavailable\",\"reason\":\"no supported VBIOS FWSEC V2/V3 descriptor parsed\"}"
        .into()
}
fn thermal_table(rom: &[u8], offset: u32) -> String {
    let mut words = [0u32; thermal::THERMAL_TABLE_MAX_RECORDS];
    match thermal::thermal_table_records(rom, offset, &mut words) {
        None => "{\"status\":\"unavailable\"}".into(),
        Some(t) => {
            let rows = words[..t.count as usize]
                .iter()
                .map(|w| format!("[{},{}]", w & 0xff, (w >> 8) & 0xffff))
                .collect::<Vec<_>>();
            format!("{{\"status\":\"parsed\",\"version\":{},\"declared\":{},\"end\":\"{:?}\",\"records\":[{}]}}", t.version, t.declared, t.end, rows.join(","))
        }
    }
}
fn main() {
    let a: Vec<String> = env::args().skip(1).collect();
    if a.len() < 2 {
        eprintln!("usage: nvrs-bridge devinit|rom|pmu-groups|volt-devices|thermal-table FILE [args]");
        std::process::exit(2);
    }
    let rom = fs::read(&a[1]).unwrap_or_else(|e| {
        eprintln!("read {}: {e}", a[1]);
        std::process::exit(2)
    });
    let out = match a[0].as_str() {
        "devinit" => devinit(&rom),
        "fwsec" => fwsec(&rom),
        "thermal-table" if a.len() == 3 => thermal_table(
            &rom,
            u32::from_str_radix(a[2].trim_start_matches("0x"), 16).unwrap_or(u32::MAX),
        ),
        "pmu-groups" if a.len() == 5 => {
            let bit = u32::from_str_radix(a[2].trim_start_matches("0x"), 16).unwrap_or(0);
            let base = u32::from_str_radix(a[3].trim_start_matches("0x"), 16).unwrap_or(0);
            let exp = u32::from_str_radix(a[4].trim_start_matches("0x"), 16).unwrap_or(0);
            let vb = pmu::Vbios::new(&rom, bit, base, exp);
            match vb {
                None => "{\"status\":\"unavailable\",\"reason\":\"BIT P v2 not found\"}".into(),
                Some(vb) => {
                    let mut groups = Vec::new();
                    for (i, g) in pmu::GROUPS.iter().enumerate() {
                        let mut bytes = vec![0u8; g.region as usize];
                        let parsed = pmu::emit(&vb, i, &mut |o, b| {
                            if let Some(x) = bytes.get_mut(o as usize) {
                                *x = b;
                            }
                        })
                        .is_some();
                        let payload = bytes.iter().map(|b| format!("{b:02x}")).collect::<String>();
                        groups.push(format!("{{\"index\":{i},\"class\":\"0x{:02x}\",\"surface\":\"0x{:x}\",\"region\":\"0x{:x}\",\"parsed\":{parsed},\"payload_hex\":\"{payload}\"}}",g.class,g.surface,g.region));
                    }
                    let tgp = pmu::pwr_policy_tgp_limits(&vb)
                        .map(|x| format!("[\"0x{:x}\",\"0x{:x}\",\"0x{:x}\"]", x.0, x.1, x.2))
                        .unwrap_or("null".into());
                    let vf=pmu::extract_vbios_vf_profile(&vb).map(|x|format!("{{\"boost_gpc_mhz\":{},\"base_gpc_mhz\":{},\"min_gpc_mhz\":{},\"boost_gpc_ndiv\":{},\"volt_min_uv\":{},\"volt_max_uv\":{}}}",x.boost_gpc_mhz,x.base_gpc_mhz,x.min_gpc_mhz,x.boost_gpc_ndiv,x.volt_min_uv,x.volt_max_uv)).unwrap_or("null".into());
                    let shape = pmu::pwr_device_status_shape(&vb)
                        .map(|x| format!("{{\"mask\":\"0x{:x}\",\"subgroup_count\":{}}}", x.0, x.1))
                        .unwrap_or("null".into());
                    format!("{{\"status\":\"parsed\",\"groups\":[{}],\"tgp_limits\":{},\"vf_profile\":{},\"pwr_device_shape\":{}}}",groups.join(","),tgp,vf,shape)
                }
            }
        }
        "volt-devices" => {
            let mut normalized = rom.clone();
            let nr = rom_descriptors::normalize_prefix(&mut normalized);
            let nbytes = nr.as_ref().map(|x| x.bytes).unwrap_or(normalized.len());
            let normalized = &normalized[..nbytes.min(normalized.len())];
            match locate_voltage_device(normalized) {
            None=>"{\"status\":\"unavailable\",\"reason\":\"BIT P v2 voltage_device_table_ptr (P[0x6c]) not found\",\"devices\":[]}".into(),
            Some(ptr) if ptr<normalized.len()=> { let p=ptr; let mut ds=[pmu_volt::VbiosVoltDevice{index:0,dev_type:0,pwm_period_raw:0,volt_step_uv:0,min_uv:0,max_uv:0};4]; let n=pmu_volt::parse_vbios_volt_devices(&normalized[p..],&mut ds);
                let rows=ds[..n].iter().map(|d|format!("{{\"index\":{},\"dev_type\":\"0x{:x}\",\"pwm_period_raw\":\"0x{:x}\",\"volt_step_uv\":{},\"min_uv\":{},\"max_uv\":{}}}",d.index,d.dev_type,d.pwm_period_raw,d.volt_step_uv,d.min_uv,d.max_uv)).collect::<Vec<_>>(); format!("{{\"status\":\"parsed\",\"table_offset\":\"0x{p:x}\",\"devices\":[{}]}}",rows.join(",")) }
            Some(ptr)=>format!("{{\"status\":\"unavailable\",\"reason\":\"BIT P[0x6c] pointer 0x{ptr:x} is outside the normalized image\",\"devices\":[]}}"),
        }
        }
        "rom" => {
            let mut norm = rom.clone();
            let n = rom_descriptors::normalize_prefix(&mut norm);
            let descriptors = rom_descriptors::parse_owned_gv100::<32>(&norm);
            let packed = u16le(&norm, 0x18)
                .and_then(|h| u16le(&norm, h as usize + 4).zip(u16le(&norm, h as usize + 6)))
                .map(|(vendor, device)| (u32::from(vendor) << 16) | u32::from(device))
                .unwrap_or(0);
            let input_len = match n {
                Ok(x) => x.bytes,
                Err(_) => norm.len(),
            };
            let val = rom_validate::validate(
                &norm[..input_len.min(norm.len())],
                packed,
                0x27,
                false,
                [0; 0x58],
            );
            let ns = match n {
                Ok(x) => format!(
                    "{{\"status\":\"0x{:x}\",\"bytes\":\"0x{:x}\"}}",
                    x.status.0, x.bytes
                ),
                Err(e) => format!("{{\"error\":\"{e:?}\"}}"),
            };
            let ds=match descriptors {Ok(d)=>format!("{{\"status\":\"parsed\",\"image_base\":\"0x{:x}\",\"images\":[{}]}}",d.image_base,d.entries().iter().map(|x|format!("{{\"relative_offset\":\"0x{:x}\",\"bytes\":\"0x{:x}\",\"extension_offset\":\"0x{:x}\",\"code_type\":\"0x{:x}\"}}",x.relative_offset,x.bytes,x.extension_offset,x.code_type)).collect::<Vec<_>>().join(",")),Err(e)=>format!("{{\"status\":\"error\",\"error\":\"{e:?}\"}}")};
            let vs=match val {Ok(v)=>format!("{{\"status\":\"0x{:x}\",\"consumed\":\"0x{:x}\",\"image_types\":\"0x{:x}\",\"diagnostic\":\"0x{:x}\"}}",v.status.0,v.consumed,v.image_types,v.diagnostics[0]),Err(e)=>format!("{{\"error\":\"{e:?}\"}}")};
            format!("{{\"normalize\":{ns},\"descriptors\":{ds},\"validate\":{vs},\"validation_inputs\":{{\"packed_pci\":\"0x{packed:x}\",\"flags\":\"0x27\",\"platform_92b\":false}}}}")
        }
        _ => {
            eprintln!("unknown command or arguments");
            std::process::exit(2)
        }
    };
    println!("{out}");
}
