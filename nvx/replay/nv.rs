
/// Appended by nvx-replay to a copy of gpu_tests.rs: answers the recorded requests on a node with the facts of one board.
#[test]
fn zz_replay_requests() {
    use std::{format, panic, string::String, vec::Vec};
    let Ok(dir) = std::env::var("REPLAY_DIR") else {
        return;
    };
    panic::set_hook(std::boxed::Box::new(|_| {}));
    let read = |name: &str| std::fs::read_to_string(format!("{dir}/{name}")).unwrap();
    let hex32 = |text: &str| u32::from_str_radix(text, 16).unwrap();
    let requests = read("requests.txt");
    let mut threads = Vec::new();
    // chips.txt: name, PMC_BOOT_0, PCI id, VBIOS file or "-".
    for chip in read("chips.txt").lines() {
        let field: Vec<String> = chip.split('\t').map(String::from).collect();
        let (boot0, pci) = (hex32(&field[1]), hex32(&field[2]));
        let registers: std::collections::HashMap<u32, u32> = read(&format!("registers-{}.txt", field[0]))
            .lines()
            .map(|line| line.split_once(' ').unwrap())
            .map(|(at, value)| (hex32(at), hex32(value)))
            .collect();
        let board: Vec<u64> = read(&format!("board-{}.txt", field[0]))
            .split(' ')
            .map(|value| u64::from_str_radix(value, 16).unwrap())
            .collect();
        let rom = (field[3] != "-").then(|| std::fs::read(&field[3]).unwrap());
        let (requests, dir) = (requests.clone(), dir.clone());
        threads.push(std::thread::spawn(move || {
            // A register that the trace of the board lacks reads 0, as in the offline stock world.
            let rd = |at: u64| registers.get(&(at as u32)).copied().unwrap_or(0);
            let try_rd = |at: u64| Some(rd(at));
            let mut text = String::new();
            for line in requests.lines() {
                // key, control, size (0: from the table), input, handles, lists behind pointers (offset:hex;...)
                let part: Vec<&str> = line.split('\t').collect();
                let id = hex32(part[1]);
                let answer = panic::catch_unwind(panic::AssertUnwindSafe(|| -> Result<(u32, Vec<u8>), &str> {
                    let (mut node, mut call, owner, device, sub) = pre_gsp_caps_node(boot0, pci);
                    let object = match id >> 16 {
                        0 => owner,
                        0x80 => device,
                        0x2080 => sub,
                        _ => return Err("CLASS"),
                    };
                    let mut size: usize = part[2].parse().unwrap();
                    if size == 0 {
                        let Some(method) = super::control_table::METHODS.iter().find(|m| m.id == id) else {
                            return Err("ABSENT");
                        };
                        size = method.param_size as usize;
                    }
                    let mut params: Vec<u8> = (0..part[3].len() / 2)
                        .map(|i| u8::from_str_radix(&part[3][2 * i..2 * i + 2], 16).unwrap())
                        .collect();
                    params.resize(size, 0);
                    for item in part[4].split(',').filter(|item| !item.is_empty()) {
                        let (at, class) = item.split_once(':').unwrap();
                        let handle = match hex32(&class[2..]) {
                            0x41 => owner,
                            0x80 => device,
                            0x2080 => sub,
                            _ => return Err("HANDLE"),
                        };
                        let at = hex32(&at[2..]) as usize;
                        params[at..at + 4].copy_from_slice(&handle.to_le_bytes());
                    }
                    let mut values = [0u32; super::node::ATTACH_REGISTERS.len()];
                    for (value, at) in values.iter_mut().zip(super::node::ATTACH_REGISTERS) {
                        *value = rd(u64::from(at));
                    }
                    let _ = node.gpu_attach_registers(0, &values);
                    if let Some(facts) = node.gpus.gpu_id_of_minor(0).and_then(|gpu| node.gpus.facts_mut(gpu)) {
                        let _ = (&facts, &try_rd, &board);
                        /*FACTS*/
                    }
                    if let Some(rom) = &rom {
                        let _ = rom;
                        /*ACTIVATE*/
                    }
                    // What nvdriver's start takes besides `activate`: after it, which would replace some of these.
                    if let Some(facts) = node.gpus.gpu_id_of_minor(0).and_then(|gpu| node.gpus.facts_mut(gpu)) {
                        // The VBIOS image as the PROM window shows it, and a register only where the world has it.
                        let word = |at: u64| {
                            rom.as_ref().map_or(0, |f| {
                                let start = f.windows(2).position(|w| w == [0x55, 0xaa]).unwrap_or(0);
                                let o = start + (at - 0x30_0000) as usize;
                                u32::from_le_bytes([0, 1, 2, 3].map(|i| f.get(o + i).copied().unwrap_or(0)))
                            })
                        };
                        let known = |at: u64| registers.get(&(at as u32)).copied();
                        let _ = (&facts, &word, &known);
                        /*LATE*/
                    }
                    call.caller = caller(0, true, 1);
                    let mut nested = std::vec![0u8; 0x10000];
                    let mut top = [0u8; 32];
                    top[0..4].copy_from_slice(&owner.to_le_bytes());
                    top[4..8].copy_from_slice(&object.to_le_bytes());
                    top[8..12].copy_from_slice(&id.to_le_bytes());
                    // A request without data has no address, as from a program.
                    // Lists behind pointers: the node takes them in one buffer and names it with nested_plan.
                    let mut lists = Vec::new();
                    for item in part.get(5).copied().unwrap_or("").split(';').filter(|item| !item.is_empty()) {
                        let (at, rest) = item.split_once(':').unwrap();
                        let (bytes, handles) = rest.split_once(':').unwrap_or((rest, ""));
                        let at = hex32(&at[2..]) as usize;
                        params[at..at + 8].copy_from_slice(&(0x2000u64 + 0x1000 * lists.len() as u64).to_le_bytes());
                        let start = lists.iter().map(|(_, list): &(usize, Vec<u8>)| list.len()).sum::<usize>();
                        let mut list: Vec<u8> = (0..bytes.len() / 2)
                            .map(|i| u8::from_str_radix(&bytes[2 * i..2 * i + 2], 16).unwrap())
                            .collect();
                        for named in handles.split(',').filter(|named| !named.is_empty()) {
                            let (at, class) = named.split_once('=').unwrap();
                            let handle = match class {
                                "0x41" => owner,
                                "0x80" => device,
                                "0x2080" => sub,
                                _ => return Err("HANDLE"),
                            };
                            let at = hex32(&at[2..]) as usize;
                            list[at..at + 4].copy_from_slice(&handle.to_le_bytes());
                        }
                        nested[start..start + list.len()].copy_from_slice(&list);
                        lists.push((at, list));
                    }
                    let address = if params.is_empty() { 0u64 } else { 0x1000 };
                    top[16..24].copy_from_slice(&address.to_le_bytes());
                    top[24..28].copy_from_slice(&(params.len() as u32).to_le_bytes());
                    let done = node.execute_full(
                        &mut super::memory::NoOs,
                        &mut super::channel::NoEngine,
                        &call,
                        &mut top,
                        &mut params,
                        if lists.is_empty() {
                            &mut nested[..]
                        } else {
                            &mut nested[..lists.iter().map(|(_, list)| list.len()).sum()]
                        },
                        &mut UserWrites::default(),
                    );
                    assert_eq!(done, 0);
                    let status = word(&top, 28);
                    // As collect.py keeps a reply: the block without its pointers, then the lists.
                    let length: usize = lists.iter().map(|(_, list)| list.len()).sum();
                    for (at, _) in &lists {
                        params[*at..*at + 8].fill(0);
                    }
                    params.extend_from_slice(&nested[..length]);
                    Ok((status, params))
                }));
                text.push_str(part[0]);
                match answer {
                    Ok(Ok((status, reply))) => {
                        text.push_str(&format!("\t{status:x}\t"));
                        for byte in &reply {
                            text.push_str(&format!("{byte:02x}"));
                        }
                    }
                    Ok(Err(why)) => text.push_str(&format!("\t{why}\t")),
                    Err(_) => text.push_str("\tPANIC\t"),
                }
                text.push('\n');
            }
            std::fs::write(format!("{dir}/answers-{}.txt", field[0]), text).unwrap();
        }));
    }
    for thread in threads {
        thread.join().unwrap();
    }
    // Which source this binary was made from: the tool compares it with the tree that it was asked for.
    std::fs::write(format!("{dir}/source.txt"), include_str!("zz_replay_source.txt")).unwrap();
}
