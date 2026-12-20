mov $r2 0x10
mov $r3 1
mov $r1 0xbeef
st b16 D[$r2+$r3*0x2] $r1
exit
