# vbios-lab 0.9.6 release notes

## What this release fixes

A long-running server grew without limit. `stock_gpu_hal_slot` and `stock_gpu_children` made one Unicorn emulator (about
240 MB) for each chip in the server process, and the server kept it: about 5.9 GB after two calls for all 12 chips.

- Both tools now run stock code in a worker process that exits, one chip at a time. The server process makes no emulator.
- Each chip's result is cached on disk, keyed by the stock object, chip, binder and the code that ran it. A repeated
  question starts no emulator. A failed run is not stored.
- The corpus file cache of the server is limited to 64 MiB, and its nvdriver literal index to two commits.

The answers are the same as in 0.9.5, with one exception: on an empty cache, the `result_sha256` of a
`stock_gpu_children` reply that is over the size budget is now the value that 0.9.5 gave from its cache.

## Changes that a caller can see

- **Tool effects:** `stock_gpu_hal_slot` (before: pure read) and `stock_gpu_children` (before: cache write) are now
  **subprocess, cache write**.
- **`unicorn_python`:** both tools need it (configuration or `VBIOSLAB_UNICORN_PYTHON`). This is new for
  `stock_gpu_hal_slot`: 0.9.5 answered without this setting, 0.9.6 refuses the call and names the setting. The worker
  process runs in that Python.
- **Cache:** `gpu-hal/` in the stock HAL cache directory (`VBIOSLAB_STOCKHAL_CACHE`, default
  `~/.cache/vbios-lab/stockhal`).
- **`VBIOSLAB_GPU_RUN_TIMEOUT`:** seconds after which a worker is stopped, for all chips of one call (default 600).

## Upgrade from 0.9.5

1. **Corpus inventory: rebuild** (the version stamp changes). See README "Upgrade an existing installation".
2. The stock call-site index (schema 9), firmware, stock HAL and evidence caches are kept.
3. Restart the server (reconnect the client). A running server keeps the old code and its memory until then.

## Known limitations

- Some caches are not limited. Each is bounded and filled once in a process: corpus index about 750 MiB, two register
  traces 610 MiB, evidence index 280 MiB (about 1 GB more while first loaded), call sites 170 MiB, program census
  150 MiB (about 1 GB more while built).
