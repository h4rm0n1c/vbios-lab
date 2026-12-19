mov $r1 -0x1
mov $r2 0x1
cmp b32 $r1 $r2
bra l #taken
mov $r0 0x1
bra #done
taken:
mov $r0 0x2
done:
exit
