# Provenance and licences for `tests/known_source`

## Nouveau open firmware sources (vendored, unmodified)

- Upstream: Linux kernel tree, `https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git`
  (also `https://github.com/torvalds/linux`), tag **v6.19**, commit
  `05f7e89ab9731565d8a62e3b5d1ec206485eeb0b` (2026-02-08).
- Vendored paths under `nouveau/nvkm/` are byte-identical copies of these upstream directories:
  - `drivers/gpu/drm/nouveau/nvkm/subdev/pmu/fuc/` (18 files: PMU fuc3/fuc4/fuc5 sources and headers)
  - `drivers/gpu/drm/nouveau/nvkm/engine/gr/fuc/` (sources and prebuilt headers)
  - `drivers/gpu/drm/nouveau/nvkm/engine/ce/fuc/` (sources and prebuilt headers)
- Per-file copyright/licence lines are in `LICENSES.tsv`. The `.fuc` sources carry the MIT-style
  permission notice, for example from `subdev/pmu/fuc/kernel.fuc`:

  > Copyright 2013 Red Hat Inc.
  >
  > Permission is hereby granted, free of charge, to any person obtaining a copy of this software and
  > associated documentation files (the "Software"), to deal in the Software without restriction,
  > including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense,
  > and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so,
  > subject to the following conditions:
  >
  > The above copyright notice and this permission notice shall be included in all copies or substantial
  > portions of the Software.
  >
  > THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, ...

  (`subdev/pmu/fuc/arith.fuc` is Copyright 2014 Martin Peres; the GR and CE files are Copyright
  2011/2013 Red Hat Inc.; generated `*.fuc*.h` headers start with
  `/* SPDX-License-Identifier: MIT */`.) The MIT terms are compatible with vbios-lab's MIT licence
  (`LICENSE` at the repository root).
- **Excluded:** `engine/sec/fuc/g98.fuc0s` and `g98.fuc0s.h`. The source is Copyright (C) 2010
  Marcin Kościelnicki and carries a GPL-2.0-or-later notice ("GNU General Public License ... version 2
  or later"), whereas the generated `g98.fuc0s.h` starts `/* SPDX-License-Identifier: MIT */`. It is not
  vendored here because its source licence is GPL and because envytools at the pinned commit cannot
  assemble it (its crypto opcode table lacks `cprecmac`, used at source line 458). See the report.

## envytools (not vendored)

- `https://github.com/envytools/envytools.git`, commit
  `f102b82381f3f11cee113d16374c87091db039d9` (2023-10-26), MIT licence (`COPYING`).
- Tests expect a built tree containing `build/envydis/envyas` and `build/envydis/envydis`
  (configured by `VBIOSLAB_ENVYTOOLS` or the normal vbios-lab configuration). No envytools files are
  copied into this repository; tests skip with a named reason when the binaries or the vendored
  sources are absent.

## Extracted documentation quotes

Quotes from `envytools/docs/hw/falcon/*.rst` at the same envytools commit are used in the report and
test docstrings to state expected behaviour from an independent source; they are not copied as code.

## No modification of vendored sources

The files under `nouveau/` are kept byte-identical to the kernel tag. The tests apply the
`/*\n*/` -> `;` preprocessing transform only to temporary copies made under `tempfile`.
