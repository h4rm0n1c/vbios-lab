# The recorder

`nv_ioctl_capture.c` is a library that you preload into a program. It writes each ioctl, mapping and poll on the driver's files as one JSON line, with the lists behind
the pointers that NVIDIA's public headers describe. It changes nothing. It started as a file of nvdriver.

    mkdir raw
    gcc -shared -fPIC -O1 -pthread -o nv_ioctl_capture.so nv_ioctl_capture.c -ldl
    NV_CAPTURE_OUT=$PWD/raw/smi.jsonl NV_CAPTURE_UVM_ABI=580 LD_PRELOAD=$PWD/nv_ioctl_capture.so nvidia-smi
    python3 -I mask.py out raw/smi.jsonl

**The raw file has the serial number and UUID of your card. Share only what `mask.py` writes**, and look at it first. To check it, put `SERIAL, UUID` in
`raw/identity` and run `python3 -I idcheck.py raw out`. Addresses, process ids and the PCI place of the card stay in the masked file.

To try it without a GPU, use `fake_client.c` with `fake_device.c`:

    gcc -shared -fPIC -o libfake.so fake_device.c && gcc -pthread -o fake_client fake_client.c -L. -lfake -Wl,-rpath,$PWD
    NV_CAPTURE_OUT=$PWD/raw/fake.jsonl NV_CAPTURE_UVM_ABI=580 LD_PRELOAD=$PWD/nv_ioctl_capture.so ./fake_client events fake.log

Other files: `pbscan.py` lists the methods in saved command memory (`NV_CAPTURE_PUSH`), `gen_580.py` makes `tables_580.h` from the public headers, `monitor.py` and
`pnp_580.py` find the identity of a monitor.
