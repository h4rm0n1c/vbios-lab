# Thermal policy, fan policy and fan cooler: what the values do

`thermal_policy` (BIT 'P' + 0x50), `fan_policy` (+ 0x5c) and `fan_cooler` (+ 0x58), version 0x10. The layouts are in [board.md](board.md). This page says what each value does.
Source: driver 580.178.04, and the PMU firmware in it for GM107, GM200, GP100, GP102 and GV100. *Inference* marks what the code does not say. No card was used for this page.

## Thermal policy: how a card lowers its limits

Each policy reads one thermal channel (`thermal_channel_index`) once per `sampling_ms`. It compares the temperature with five thresholds. Each threshold is the current limit (`limit_rated_c`
at the start) plus one of `offsets_c`. `thresholds_c` has the sums.

| `thresholds_c` | The temperature is | Action |
|---|---|---|
| `lowest_above` | above it | go to the lowest level at once |
| `steps_down_above` | above it | `steps_down` steps down |
| `one_step_down_above` | above it | one step down |
| `hold_from` | equal to or above it | no change |
| | below `hold_from` | `steps_up` steps up |
| `release_below` | below it | remove the limit at once |

The first line that applies counts; `release_below` comes before `hold_from`. Stock refuses a table whose thresholds are not in falling order, and `vbios-lab` does the same.
An offset of 1000 or 1024 degrees has no special meaning: no sensor gets there, so the action never comes. When software moves the limit, all thresholds but the first move with it.

What one step is, by `policy_type` (`changes`):

| Type | `changes` | One step | Where it runs |
|---|---|---|---|
| 1 | `vpstate` | one virtual P-state; no image has this type | driver |
| 2 | `vf_point` | one point of the voltage and frequency table, as a clock limit; after the last point one P-state | driver; PMU of GM200 |
| 3 | `voltage` | `voltage_step_uv`; after the lowest voltage one P-state | driver; PMU of GM200 |
| 4 | `power_limit` | `power_step_mw` of the limit of a power policy, between the minimum and the top of that policy | PMU of GP100, GP102, GV100 |

- `not_below_base_clock` (types 1 to 3): the policy does not go below the clock of the virtual P-state for the rated power.
- `power_policy` (type 4): the field in the header of the [power policy table](power-policy.md) that names the policy whose limit changes. Most boards have two thermal policies of this type, one
  for `power_target_index` and one for `power_target_floor_index`.
- Type 4 starts a step down at the measured power, not at the old limit. So a card that is far below its limit gets the lower limit at once.
- `power_step_mw`: the unit is an *inference*. All boards have 5,000 or 2,500.
- `curve`: three points of virtual P-state and temperature. Stock checks and stores them; what uses them is not known. No image has them.

Header: `platform_request_policy_index` is the policy that the platform (control 0x20800ad1) can lower. `memory_policy_index` is the policy of the memory temperature. `acoustic_policy_index`
(the target temperature that a user can set) and `slowdown_policy_index` are an *inference* from the order of bits in a capability reply. `hotspot_offset_c`: taken off a hotspot sensor.

`unknown`: bytes 12 and 13 (0xff on all boards) and dword 24 bits 16 and 17 are copied and compared with nothing. Dword 24 bits 18 to 25 can select the power policy of type 4 on chips with a feature
bit that was not looked up; the value is 63 on most boards, which no such chip accepts.

## Fan policy: from a temperature to a fan speed

The firmware does not use the temperature as it comes. It has a fast and a slow filter, and the curve reads the slow one:

    each sampling_ms:
      fast += (T - fast) * fast_gain
      every slow_every_samples times:
        width = width_cooling_c if slow >= fast else width_heating_c
        r     = |slow - fast| / width
        slow += (fast - slow) * min(slow_gain_min + slow_gain_max * r ^ slow_gain_exponent, slow_gain_max)
      out = curve(slow)

Most boards have `slow_gain_min` 0.001, `slow_gain_max` 0.999, exponent 10 and widths of 4 degrees (heating) and 16 degrees (cooling): the fan ignores a change that is smaller than most of the width, and
follows a change of the full width at once. So a fan speeds up 4 times earlier than it slows down. These are not the gains of a PID controller, and the two slow gains add up to 1.0 on every board.

- `curve`: two straight lines through the middle point. They go on past the first and the last point; the cooler table sets the lowest and highest duty.
- `controls`: `duty` = the curve gives a PWM duty, `speed` = it gives rpm, and the cooler must have a speed loop (type 2).
- `fan_stop`: null = the board cannot stop its fan. The fan stops when the slow temperature is below `stop_below_c` and the filtered power of `power_channel_index` is below `stop_below_mw`. It
  starts when one of them reaches `start_from_c` or `start_from_mw`, and then runs for `minimum_run_ms` at the lowest duty. Without a power channel only the temperature counts. The PMU of GM107 has
  no code for this. mW is an *inference*.
- Header `policy_indexes`: two fan policies with a role each; which role is not known.

## Fan cooler

- `tach_pulses_per_revolution`: speed = 60 x pulse frequency / this.
- `speed_gain` (type 2): duty changes by (target - measured) / `rpm_max` x `speed_gain` x `duty_max_percent` for each period. `max_duty_drop_percent`: the new duty is at most this much below the measured duty.
- `max_fan_hold_ms`, `max_fan_duty_percent`: after a thermal event the fan stays at this duty for this time.
- `pwm_scale` must be 1.0 and `pwm_offset` 0, or stock refuses the cooler. The names are an *inference*.

Not read by stock: fan policy byte 20, and bytes 50 to 52; fan cooler word 24.
