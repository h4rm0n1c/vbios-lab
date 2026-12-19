// documentation gap: data.rst says unaligned accesses are unsupported/botched
mov $r2 0x11
ld b32 $r1 D[$r2]
exit
