// no execution model for SLEEPING state
bset $flags $p0
sleep $p0
mov $r1 1
exit
