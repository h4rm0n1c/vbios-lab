/// Appended by nvx-ctldiff to a scratch copy of gpu_tests.rs: the answer of every device and subdevice control for one chip.
#[test]
fn zz_dump_controls() {
    use std::{fmt::Write, panic};
    let Ok(out) = std::env::var("CTL_DUMP") else {
        return;
    };
    let boot0 = u32::from_str_radix(&std::env::var("CTL_BOOT0").unwrap(), 16).unwrap();
    let pci = u32::from_str_radix(&std::env::var("CTL_PCI").unwrap(), 16).unwrap();
    let mut text = String::from("{\n");
    let mut seen = std::collections::BTreeMap::new();
    for m in super::control_table::METHODS.iter() {
        if matches!(m.id >> 16, 0x80 | 0x2080) {
            seen.insert(m.id, m.param_size as usize);
        }
    }
    let mut first = true;
    for (id, size) in seen {
        for (form, fill) in [("zero", 0u32), ("ones", 1)] {
            if form == "ones" && size < 4 {
                continue;
            }
            let r = panic::catch_unwind(|| {
                let (mut node, mut call, owner, device, sub) = pre_gsp_caps_node(boot0, pci);
                /*ACTIVATE*/
                call.caller = caller(0, true, 1);
                let mut engine = super::channel::NoEngine;
                let mut params = std::vec![0u8; size];
                for i in 0..4 {
                    if fill == 1 && i * 4 + 4 <= size {
                        params[i * 4] = 1;
                    }
                }
                let mut nested = std::vec![0u8; 0x10000];
                let object = if id >> 16 == 0x80 { device } else { sub };
                let st = capability_control(
                    &mut node,
                    &mut engine,
                    &call,
                    [owner, object],
                    id,
                    &mut params,
                    &mut nested,
                );
                (st, params)
            });
            if !first {
                text.push_str(",\n");
            }
            first = false;
            write!(text, "\"{id:08x}/{form}\": ").unwrap();
            match r {
                Ok((st, p)) => {
                    write!(text, "[{st}, \"").unwrap();
                    for b in &p {
                        write!(text, "{b:02x}").unwrap();
                    }
                    text.push_str("\"]");
                }
                Err(_) => text.push_str("null"),
            }
        }
    }
    text.push_str("\n}\n");
    std::fs::write(out, text).unwrap();
}
