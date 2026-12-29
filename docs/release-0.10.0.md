# vbios-lab 0.10.0 release notes

vbios-lab reads what a VBIOS holds. nvx-tools, a second project of the same author, runs the stock driver's code offline and shows what the driver does with it.
Both used the same driver file and the same names, so they are now one project.

## New

- **`nvx/`**: all of nvx-tools, with its history. Its commands did not change. `nvx/setup.sh` no longer fetches a copy of vbios-lab: it uses the one that it is in.
- **`nvx-vbios`**, a new command: which stock functions use each byte of a GM107 VBIOS, and which registers its value reaches (`record`, `follow`, `map`, `check`,
  `explain`). It comes with the map of the GTX 750 Ti image: 90 tables, 2,112 field rows, 11,374 links.
- **Five MCP tools**: `driver_model`, `vbios_explain`, `stock_run`, `pmu_handler`, `research_job` ([mcp-tools.md](mcp-tools.md#research-tools-nvx)). The first two
  need no file of NVIDIA. Commands that take longer than a request run as jobs.

## Not changed

The decoders. 1,211 different images give the same decoded fields as with 0.9.8.

## Different rules for the two parts

`vbioslab/` keeps its rules: a decoder is released only after it agrees with the stock driver or an independent source over the whole corpus. `nvx/` is a set of
research tools with lighter tests. Its answers have grades, and its README says for each tool what it cannot prove. No decoder reads a file of `nvx/`.

## Changed limits

- The list of tools that a client reads at the start grew from 64 to 69 KB, so its limit in the qualification is now 72 KiB. The limit for each answer is still 64 KiB.

## Upgrading

1. Rebuild the corpus inventory (`python3 -m vbioslab inventory OUT.json DIR...`); the server refuses one of another version and gives the command.
2. The call-site index of 0.9.8 is used as it is.
3. Optional: `nvx/setup.sh NV-KERNEL.O_BINARY GTX750TI.rom` for the three tools that run stock code. If you have `deps/` of nvx-tools, set `NVX_DEPS` to it, or move
   it to `nvx/deps` and run `setup.sh` again.

## Known limits

- The model and the VBIOS map are of driver 580.178.04. The map is of one GM107 board and one start of the driver.
- The comparisons build and run the code of the nvdriver tree that you give them.
- Not tested in this release: `nvx-replay --chip GV100`, `nvx-ctldiff run gp102`, `nvx-exec sweep` (and `who`), `nvx-match match`.
