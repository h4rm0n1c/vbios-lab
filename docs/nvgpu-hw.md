# NVIDIA nvgpu hardware headers

`nvgpu_hw` and `nv_names_check` read NVIDIA's public nvgpu hardware headers (`hw_<unit>_<chip>.h`, one
directory per chip) as an independent source for register names, field names and numeric values. The headers
are public layout in the sense of [layers.md](layers.md): they say what NVIDIA's open nvgpu driver calls a
register or a value, not what the stock 580.178.04 driver does with it.

The headers are not part of this repository. Fetch a pinned snapshot, then configure it:

```
python3 tools/fetch_nvgpu_hw.py COMMIT /path/to/reference
```

`COMMIT` is a full 40-digit commit of `OE4T/linux-nvgpu`. The helper makes GitHub `GET` requests for that commit's Git tree and the
`drivers/gpu/nvgpu/include/nvgpu/hw/` header blobs, writes them below
`/path/to/reference/nvgpu-hw/COMMIT/`, checks that the NVIDIA permission notice is present in one fetched header (`gk20a/hw_gr_gk20a.h`), and writes `SHA256SUMS` and `SOURCE.json` (repository, commit, directory, header count) beside them. It
writes nothing else. Then set `nvgpu_hw` (`VBIOSLAB_NVGPU_HW`) to that directory. Keep the NVIDIA notice with any
copy you redistribute.

## `nvgpu_hw`

Inputs: `name` (substring of a macro name), `address` (a register address) or `value` (a numeric
value); when more than one is supplied, `name` takes precedence over `address`, then `value`. optional `chip`, `unit` and `limit` (default 100). A match has `chip`, `unit`, `name`, `kind`
(`register`, `field` or `value`, from the `_r`, `_f`/`_m`/`_s` and `_v` suffixes), `value`, `expression` (the
unevaluated text where the expression is not a plain number), `header` and `line`. Address matches are
registers only and value matches are `value` macros only. Macros whose body is not a parenthesised expression
are not indexed. Without a configured snapshot the reply is `{"error": ..., "count": 0}`.

## `nv_names_check`

Inputs: `paths` (files or directories; `.rs`, `.c` and `.h` files are read, build and hidden directories
are skipped), optional `chips`. It extracts `const NAME = 0x...;` and `#define NAME 0x...` constants and
compares each with the headers of the chip named in its path (all chips when the path names none).

- `findings`: a constant whose name matches a header name but whose value differs (`name_value_conflict`, only for
  numeric value families), or whose value equals a different register of the same chip family
  (`register_name_conflict`, only when the source path names the chip). Each finding cites the source file and
  line and the header, line and name.
- `ambiguous`: several candidate names, or a register that may be chip-relative or include a base address.
  Not a conflict and not a confirmation.
- `unknown_count`, `unknown_sample`: constants with no matching name. Absence from the headers says nothing
  about the constant.

The match is by normalised name (prefixes such as `NV_PGRAPH_` and the `_v/_f/_m/_s/_r` suffixes are removed,
underscores ignored), so a finding is a lead to read, not a proof that the source is wrong. The check is a
text comparison; it does not evaluate expressions in the source.
