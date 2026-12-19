# What a stock function needs before it runs

Running a stock function on a bare object faults on the first thing it needs: an object that does not exist yet, a field that nothing wrote, or an input that comes from the OS or the machine. Two stock-execution studies found such facts by faulting and tracing back. `vbioslab/stock_prerequisites.json` records them so the next study starts from them.

This is a plain data file. Nothing reads it, and it is not a query tool. Read it before you construct objects for a stock lifecycle function, and add to it when you find another.

## Where the related facts already are

| Fact | Where |
|---|---|
| Which child object is at which GPU offset, its class, create function, HAL binders in order, stage bodies and meta slots | `nvoc_classes.json`; `python3 -m vbioslab nvoc` and `stock_fields` read it |
| The argument order of each binder, with the create-function call site | `binder_forms.json`; see `stock-hal.md` |

The child offsets named in the two studies (OBJBUS `GPU+0x1f78`, GraphicsManager `0x1fb8`, Jtag `0x1e70`, OBJFUSE `0x1e78`, OBJBIF `0x1e88`, ClockManager `0x2058`, Perf `0x2068`, Therm `0x2078`) and their create functions agree with `nvoc_classes.json`. They are not copied into the prerequisites file.

## Row format

`facts` is a list. Each row has:

- `id`, `kind` (`requires-object`, `requires-field`, `external-input`, `order` or `open`), `subject` (the stock function or stage that needs it) and `statement`.
- `evidence`: what faulted where, or which read showed it.
- `status`: `verified` (re-checked against the stock object when it was recorded), `reported` (taken from a study's write-up and not re-checked) or `open` (a known gap or a conflict).
- `source`: which study reported it; `unresolved` says what remains unknown.

An `open` row is kept on purpose. It records a failure that is not explained yet, so the next investigation does not rediscover it as new, and does not work around it with a guessed value.

## What would justify more

Two studies on one thread (VOLT and clock) do not show what a general tool should look like. A resolver that answers "what must I construct before calling F" needs the rows to be machine-checkable, and today most are prose. Build it when a third study on a different thread needs the same kind of facts, and use that study's rows to decide the shape. Until then, add rows here.
