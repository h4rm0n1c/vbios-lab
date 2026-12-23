# PMU memory scripts (`vbios-lab memseq`)

Stock 580.178.04 changes the memory clock of Maxwell and Pascal boards with a script that the PMU runs (unit 0x02).
`vbioslab/memseq.py` reads such scripts and answers the usual questions about them. It is a command, not an MCP tool.

| Command | Answer |
|---|---|
| `list SOURCE` | the scripts in a source, their size, the result buffer they need, and format problems |
| `show SOURCE#NAME` | the steps in order. With `--rom --strap --mhz`: which writes `memprog` derives, and each difference |
| `state SOURCE#A SOURCE#B ...` | each register change, with the value before it, over scripts that run one after another |
| `diff SOURCE#A SOURCE#B` | the order of the register writes, polls and delays of two scripts, aligned (a write step counts once per register). `0x10fxxx` and `0x9a0xxx` get one name, `fb+xxx` |
| `run SOURCE#NAME` | the script on the stock GP10x PMU handler, offline: accepted or refused, with the reason |

Sources: an mmiotrace of the window through which the CPU writes the script (found without an address), the output of
`nvx-trace pmu --script`, word arrays in Rust sources, and JSON.

## Format

A step is `length << 16 | opcode` and its arguments. The length counts the first word.

| Opcode | Meaning | Arguments |
|---|---|---|
| 0x21 | register writes | register, value, ... |
| 0x00, 0x01, 0x15 | set the expected value; set the register; poll `register & mask == value` | value; register; mask, timeout in ns |
| 0x13, 0x2e | delay in ns | time |
| 0x20 | stop (1) or start (0) memory traffic | 2 |
| 0x34 | time stamp into a slot of the result buffer | slot |
| 0x16 | end | 1 |

Other opcodes that the handler accepts are shown by number.

## What was compared

- The three P40 scripts found in the public trace equal the scripts decoded by hand (`regress/memseq-p40.json`).
- `run`: all 38 scripts in five sources (boards P40, GTX 750 Ti, GTX 1070, 1070 Ti, 1080 and P106-090; some sources share a script) are accepted,
  each poll matches at its first read, and each script write is done
  in order. The tests hold the three P40 scripts; the others were run by hand on 23 December 2026. A script without an end step, with an unknown or refused opcode, with an odd write step, with a write to the
  trapped register, or with a result buffer that is too small is refused.

## Limits

- `run` uses one image, GP10x `0x114f698`. A script from a GM107 is accepted there, but its own PMU was not run.
- A name that ends in `+oldN` in a trace: the script was completed by N words from an earlier write. The CPU rewrote only a part of
  the buffer, or the trace lost writes. Do not use it as a captured script without a check.
- Each poll in `run` gets the value it waits for. `poll_reads` above `polls` means that a poll did not match at once.
- Register replies, time and the ready handshake are invented. "Accepted" means that the interpreter does not stop. It does not
  mean that training passes, that the clock changes, or that the script is safe on a board.
- `diff` shows order only. An order that two captures share is what stock does. It is not proof that the order is necessary.
- `state` knows only the values that the listed scripts write. The first value of each register is unknown.
