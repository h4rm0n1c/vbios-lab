mov $r2 0x80
mov $sp $r2
mov $r5 0xdeadbeef
st b32 D[$sp+0x4] $r5
ld b16 $r1 D[$sp+0x6]
exit
