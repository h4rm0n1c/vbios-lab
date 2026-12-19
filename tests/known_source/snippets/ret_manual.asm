mov $r1 #target
push $r1
ret
target:
mov $r0 0x5
exit
