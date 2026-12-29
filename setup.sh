#!/bin/bash
# setup.sh NV-KERNEL.O_BINARY [GTX750TI.rom]: fill the folder deps/. See README.md, "Setup". It can run again: what is there stays.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); d=${NVX_DEPS:-$here/deps}
object=$(readlink -f "${1:?usage: setup.sh NV-KERNEL.O_BINARY [GTX750TI.rom]}"); rom=${2:+$(readlink -f "$2")}
echo "5269a23ffba19a17fe16f076463e7ad4151254659441d1711bee6c6221ff6f4b  $object" | sha256sum -c --quiet || { echo "not nv-kernel.o_binary of 580.178.04"; exit 1; }
mkdir -p "$d"/{roms,p40,v100}; cd "$d"
get() { # folder, URL, commit or tag
    [[ ! -e $1/.git ]] || return 0
    git init -q "$1"; git -C "$1" fetch -q --depth 1 "$2" "$3"; git -C "$1" checkout -q FETCH_HEAD; echo "$1: done"; }
get nvdriver https://github.com/nvdriver/nvdriver 0ec167a0a3c1994945d9ed9160a5b19d26d23ac7 &
get vbios-lab https://github.com/h4rm0n1c/vbios-lab v0.9.7 &
get envytools https://github.com/envytools/envytools f102b82381f3f11cee113d16374c87091db039d9 &
get open-gpu-kernel-modules https://github.com/NVIDIA/open-gpu-kernel-modules 580.178.04 &
{ [[ -x venv/bin/python3 ]] || { python3 -m venv venv; venv/bin/pip -q install unicorn==2.1.4 capstone==5.0.6 pyelftools==0.32 tree-sitter==0.25.2 tree-sitter-c==0.24.2 tree-sitter-rust==0.24.2; }; echo "venv: done"; } &
for j in $(jobs -p); do wait "$j"; done
[[ -x envytools/build/envydis/envydis ]] || { cmake -S envytools -B envytools/build -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCYTHON_EXECUTABLE=CYTHON_EXECUTABLE-NOTFOUND > envytools.log && make -C envytools/build -j4 >> envytools.log 2>&1; }
ln -sfn "$object" nv-kernel.o_binary
cat > config.json <<J
{"envytools": "$d/envytools", "nvdriver": "$d/nvdriver", "nvdriver_src": "$d/nvdriver", "nvdriver_rev": "HEAD", "stock_object": "$d/nv-kernel.o_binary",
 "unicorn_python": "$d/venv/bin/python3", "traces": [{"name": "gm107-start", "chip": "GM107", "path": "$d/gm107/qemu.log.gz", "format": "qemu-vfio"}]}
J
[[ -d layers ]] || tar xJf "$here/data/layers.tar.xz"
[[ -d runs ]] || tar xJf "$here/data/runs.tar.xz"
[[ -f model/model.sqlite ]] || { mkdir -p model; xz -dc "$here/model/model.sqlite.xz" > model/model.new; mv model/model.new model/model.sqlite; }
[[ -d recordings ]] || { mkdir recordings; for f in "$here"/recordings/*.tar.xz; do tar xJf "$f" -C recordings; done; }
venv/bin/python3 "$here/make_v100_inputs.py" "$d/v100"
if [[ -n $rom ]]; then
    venv/bin/python3 "$here/make_gm107_inputs.py" "$rom"
    mkdir -p vbios/stock vbios/results
    ln -sfn ../gm107/vbios.rom vbios/gm107-vbios.rom; ln -sfn ../model/model.sqlite vbios/model-base.sqlite; ln -sfn "$here/data/vbios/names" vbios/names
    ln -sfn ../../nv-instructions.sqlite vbios/stock/nv-instructions.sqlite; ln -sfn "$here/data/vbios/recorded-writes.tsv" vbios/stock/recorded-writes.tsv
    [[ -f vbios/results/model.sqlite ]] || { tar xJf "$here/data/vbios-gm107.tar.xz" -C vbios/results && NVX_DEPS=$d "$here/nvx-vbios" load; }
else echo "no GTX 750 Ti VBIOS given: nvx-exec has no GM107 world, and nvx-vbios has no image"; fi
