// documentation gap: branch.rst does not define bra bW $rN imm e/ne
mov $r1 5
bra b32 $r1 0x5 e #tgt
mov $r0 1
tgt:
mov $r0 2
exit
