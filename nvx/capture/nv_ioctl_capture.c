// LD_PRELOAD shim: records what a userspace process does with /dev/nvidia* as JSON lines: every ioctl, every mmap/munmap/mremap of such a
// file, and every poll that waits on one. It only reads the caller's memory (checked reads, before and after the real call, which it makes
// once with the caller's own arguments); it changes nothing.
//
//   gcc -shared -fPIC -O1 -pthread -o nv_ioctl_capture.so nv_ioctl_capture.c -ldl
//   NV_CAPTURE_OUT=/path/capture.jsonl NV_CAPTURE_UVM_ABI=580 LD_PRELOAD=./nv_ioctl_capture.so <workload>
//
// Ioctl record: seq, pid, tid, t_ns (CLOCK_MONOTONIC when the call started; comparable across the processes of one boot that share a time
// namespace, since each namespace may offset the clock), dur_ns, dev, fd, request, nr, rc, errno, "in" (top-level struct before), "out"
// (after), and for RM_CONTROL (0x2a) / RM_ALLOC (0x2b), NVKMS (0x0), and DRM buffer ioctls the nested parameter buffer "pin"/"pout".
// seq counts in one process (a forked child goes on from its parent's number): order the calls of several processes by t_ns.
// Event record: seq, pid, tid, t_ns, dur_ns, "call" ("mmap", "munmap", "mremap", "poll", "poll_limit", "maps_full"), and its arguments
// and result. It has no "nr" and no "in". A mapping call is recorded when it maps an NVIDIA file or touches a place where one is mapped.
//
// Nothing is cut without a mark:
//   - a parameter buffer over MAX_PARAM_BYTES, or one that cannot be allocated or read in full: "param_truncated":true, "param_size",
//     "param_kept_in", "param_kept_out";
//   - a list behind a pointer that was not saved in full: "cut":true in its "nested" item ("size" is the full length);
//   - a top-level block: "top_size" (bytes wanted, or 0 if this UVM request has no known size) next to what was kept in "in"/"out";
//   - a poll with more fds than are kept: "fds_cut":true. After POLL_LIMIT poll records one "poll_limit" record and no more.
// Local changes to the upstream file (nvdriver 7afb4d39a), all for one full recording of stock 580.178.04 (NV_CAPTURE_UVM_ABI=580):
//   - An allocation with paramsSize 0 has the size of its class (alloc_sizes_580.h); such a record has "param_source":"class".
//     A block of a class that the table does not have (or has without a size) is not read, and the record says so.
//   - The lists of NESTED (tables_580.h, made by gen_580.py) are followed and recorded as
//     "nested":[{"at":offset of the pointer,"size":bytes,"in":..,"out":..}].
//   - NVKMS: the pointers of a mode set, a LUT, a flip (the list of heads and the LUTs inside each, "of": the number of the list that holds the
//     pointer, "at" then counts in that list), a mode's validation text and a clip list are followed too (NVKMS, tables_580.h).
//   - An address of the program that is in no list is not followed; its offset is in "unfollowed".
//   - UVM blocks have the size of their struct (tables_580.h); without NV_CAPTURE_UVM_ABI only 512 bytes are kept.
//   - The pointer of NV_ESC_IOCTL_XFER_CMD (0xd3) is followed like a control's block.
//   - NV_CAPTURE_BLIND=1: for an address that is in no list, up to BLIND_BYTES at it are kept before and after, as
//     "blind":[{"at":offset,"in":..,"out":..}]. Their size is not known: this is for controls that no public header describes.
//   - NV_CAPTURE_PUSH=FOLDER: what the program wrote to its own command memory, which no ioctl carries. Each mapping of a memory object
//     (class 0x3e, 0x40, 0x71 or from the video heap) is copied to FOLDER just before the program removes it, at exit, and when the program
//     calls nvcap_snapshot(). Mappings of other objects (register windows as the usermode doorbell) are never read. A "snapshot" record names
//     each copy, or says why there is none. The copies hold whatever is in that memory (also pictures): raw, never to leave the machine; pbscan.py
//     takes the methods out of them. Not in them: what was overwritten before the copy (ring wrap), what an MME macro sends from the GPU,
//     memory that the program never mapped with a driver file, and anything of a program that ends by _exit or a signal without unmapping.
// No other nested pointers are followed. Not seen at all: calls that a program makes with syscall() itself, epoll, select, open and close.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <time.h>
#include <unistd.h>

static FILE *out;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER, maps_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_once_t ioctl_once = PTHREAD_ONCE_INIT;
static pthread_once_t out_once = PTHREAD_ONCE_INIT;
static unsigned long seq;
static int (*real_ioctl)(int, unsigned long, ...);
/* NULL until the constructor has run: the calls before that go to the kernel directly. */
static void *(*real_mmap)(void *, size_t, int, int, int, off_t);
static int (*real_munmap)(void *, size_t);
static void *(*real_mremap)(void *, size_t, size_t, int, ...);
static int (*real_poll)(struct pollfd *, nfds_t, int);
static int (*real_ppoll)(struct pollfd *, nfds_t, const struct timespec *, const sigset_t *);
static __thread int busy; /* in the recorder: a signal handler must not come in again */

static int uvm_abi, blind;
static const char *push_dir;

enum { RM_ALLOC_EVENT_PARAMS = 24 }; /* NV0005_ALLOC_PARAMETERS */

#include "tables_580.h"

static struct uvm_layout uvm_layout_for(unsigned long request) {
    for (size_t i = 0; i < sizeof UVM_BLOCKS / sizeof *UVM_BLOCKS; i++)
        if (UVM_BLOCKS[i].request == request) return UVM_BLOCKS[i];
    return (struct uvm_layout){0, 0, 0};
}

/* Upper bound per nested parameter buffer (pin/pout) so a bogus length cannot OOM the caller. */
static const size_t MAX_PARAM_BYTES = 16UL << 20;

static void resolve_real_ioctl(void) {
    real_ioctl = dlsym(RTLD_NEXT, "ioctl");
}

/* A fork must not happen while another thread holds a lock: the child would wait for it for ever. */
static void before_fork(void) {
    pthread_mutex_lock(&maps_lock);
    pthread_mutex_lock(&lock);
}

static void after_fork(void) {
    pthread_mutex_unlock(&lock);
    pthread_mutex_unlock(&maps_lock);
}

__attribute__((constructor)) static void start(void) {
    int saved = errno;
    real_mmap = dlsym(RTLD_NEXT, "mmap");
    real_munmap = dlsym(RTLD_NEXT, "munmap");
    real_mremap = dlsym(RTLD_NEXT, "mremap");
    real_poll = dlsym(RTLD_NEXT, "poll");
    real_ppoll = dlsym(RTLD_NEXT, "ppoll");
    pthread_atfork(before_fork, after_fork, after_fork);
    errno = saved;
}

static void open_capture_out(void) {
    const char *path = getenv("NV_CAPTURE_OUT");
    const char *abi = getenv("NV_CAPTURE_UVM_ABI");
    if (abi && strcmp(abi, "580") == 0) uvm_abi = 580;
    if (abi && strcmp(abi, "620") == 0) uvm_abi = 620;
    const char *b = getenv("NV_CAPTURE_BLIND"), *push = getenv("NV_CAPTURE_PUSH");
    blind = b && strcmp(b, "1") == 0;
    push_dir = push && push[0] ? push : NULL;
    out = fopen(path ? path : "/dev/stderr", "ae");
    if (out) setvbuf(out, NULL, _IOFBF, 1 << 16);
}

static long long now(void) {
    struct timespec t = {0, 0};
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (long long)t.tv_sec * 1000000000LL + t.tv_nsec;
}

/* One record at a time, also across the processes of a fork, which write to the same file. */
static int record_begin(long long t0, long long t1) {
    int cancel = 0;
    pthread_setcancelstate(PTHREAD_CANCEL_DISABLE, &cancel); /* a cancelled thread must not keep the lock */
    pthread_mutex_lock(&lock);
    struct flock all = {.l_type = F_WRLCK, .l_whence = SEEK_SET};
    fcntl(fileno(out), F_SETLKW, &all); /* fails for a terminal or a pipe, which is as before */
    fprintf(out, "{\"seq\":%lu,\"pid\":%ld,\"tid\":%ld,\"t_ns\":%lld,\"dur_ns\":%lld", seq++, (long)getpid(), (long)syscall(SYS_gettid), t0,
            t1 > t0 ? t1 - t0 : 0);
    return cancel;
}

static void record_end(int cancel) {
    fprintf(out, "}\n");
    fflush(out);
    struct flock all = {.l_type = F_UNLCK, .l_whence = SEEK_SET};
    fcntl(fileno(out), F_SETLK, &all);
    pthread_mutex_unlock(&lock);
    pthread_setcancelstate(cancel, NULL);
}

/* 1 and the path in `dev` if the descriptor is a file of the driver. */
static int nv_file(int fd, char dev[128]) {
    char link[64];
    dev[0] = 0;
    if (fd < 0) return 0;
    snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
    ssize_t dn = readlink(link, dev, 127);
    if (dn <= 0) return 0;
    dev[dn] = 0;
    return strncmp(dev, "/dev/nvidia", 11) == 0 || (getenv("NV_CAPTURE_DRM") && strncmp(dev, "/dev/dri/", 9) == 0);
}

static size_t safe_read(const void *p, void *dst, size_t n) {
    size_t done = 0;
    if (!p) return 0;
    while (done < n) {
        size_t step = 4096 - (((uintptr_t)p + done) & 4095);
        if (step > n - done) step = n - done;
        struct iovec l = {(char *)dst + done, step}, r = {(char *)p + done, step};
        if (process_vm_readv(getpid(), &l, 1, &r, 1, 0) != (ssize_t)step) break;
        done += step;
    }
    return done;
}

#include "alloc_sizes_580.h"

static uint32_t class_size(uint32_t cls) {
    size_t lo = 0, hi = sizeof ALLOC_SIZES_580 / sizeof *ALLOC_SIZES_580;
    while (lo < hi) {
        size_t mid = (lo + hi) / 2;
        if (ALLOC_SIZES_580[mid].cls == cls) return ALLOC_SIZES_580[mid].size;
        if (ALLOC_SIZES_580[mid].cls < cls) lo = mid + 1;
        else hi = mid;
    }
    return 0; /* unknown class: nothing is read */
}

enum { MAPS = 4096, OBJECTS = 1 << 16, MAP_FDS = 4096, BLIND_PTRS = 8, BLIND_BYTES = 256 };
/* Which class each handle is, and which object the last RM_MAP_MEMORY put on a descriptor: all with maps_lock. */
static struct object { uint32_t client, handle, class; } objects[OBJECTS];
static size_t object_count;
static struct fd_object { uint32_t class, handle; uint64_t offset; int fd; } fd_objects[MAP_FDS];
static size_t fd_count;

static void object_set(uint32_t client, uint32_t handle, uint32_t class) {
    size_t i = 0;
    while (i < object_count && (objects[i].client != client || objects[i].handle != handle)) i++;
    if (i == OBJECTS) return; /* its mappings are then of an unknown class and are not read */
    if (i == object_count) object_count++;
    objects[i] = (struct object){client, handle, class};
}

static void track_objects(unsigned nr, const unsigned char *top, size_t n) {
    uint32_t w[13] = {0};
    memcpy(w, top, n < sizeof w ? n : sizeof w);
    pthread_mutex_lock(&maps_lock);
    if ((nr == 0x2b || nr == 0x27) && n >= 16) { /* RM_ALLOC, RM_ALLOC_MEMORY: client, parent, new, class */
        object_set(w[0], w[2], w[3]);
    } else if (nr == 0x4a && n >= 48 && (w[2] == 2 || w[2] == 14) && !w[5]) { /* video heap: function, status, hMemory */
        object_set(w[0], w[11], 0x40);
    } else if (nr == 0x4e && n >= 52 && !w[10]) { /* RM_MAP_MEMORY: client, device, memory, .., offset, .., fd */
        struct fd_object f = {0, w[2], 0, (int)w[12]};
        memcpy(&f.offset, top + 16, 8);
        for (size_t i = 0; i < object_count; i++)
            if (objects[i].client == w[0] && objects[i].handle == w[2]) f.class = objects[i].class;
        size_t i = 0;
        while (i < fd_count && fd_objects[i].fd != f.fd) i++;
        if (i < MAP_FDS) {
            fd_objects[i] = f;
            if (i == fd_count) fd_count++;
        }
    }
    pthread_mutex_unlock(&maps_lock);
}

/* The lists of one control. A list over NESTED_BYTES (a count that makes no sense) is cut; the record then says so. */
/* A call of NVKMS has more: a mode set has a pair of LUT pointers for each head, a flip has the list of heads with such a pair in each item. */
enum { NESTED_PTRS = 3, NVKMS_PTRS = 72, NESTED_BYTES = 65536 };
/* of: -1, or the list in whose bytes the pointer stands; `at` is then the offset in that list. */
struct nested { uint64_t ptr; size_t want, keep, in_n; unsigned at; int of; unsigned char *in, *out; };

/* Reads one list before the call: ptr, want, at and of are set. */
static void nested_read(struct nested *e) {
    e->keep = e->want > NESTED_BYTES ? NESTED_BYTES : e->want;
    e->in = malloc(e->keep);
    e->out = malloc(e->keep);
    if (e->in && e->out)
        e->in_n = safe_read((void *)(uintptr_t)e->ptr, e->in, e->keep);
    else
        e->keep = 0; /* the item is still recorded, as cut */
}

/* Reads the lists before the call. */
static int nested_before(uint32_t cmd, const unsigned char *params, size_t n, struct nested *list) {
    int used = 0;
    for (size_t i = 0; i < sizeof NESTED / sizeof *NESTED && used < NESTED_PTRS; i++) {
        const struct nested_rule *rule = &NESTED[i];
        if (rule->cmd != cmd) continue;
        struct nested *e = &list[used];
        memset(e, 0, sizeof *e);
        e->at = rule->ptr;
        e->of = -1;
        if (n < e->at + 8u || n < (size_t)rule->count_at + rule->count_size) continue;
        memcpy(&e->ptr, params + e->at, 8);
        uint32_t count = 0;
        memcpy(&count, params + rule->count_at, rule->count_size);
        if (rule->square && count > 0xffff) count = 0xffff;
        e->want = rule->count_size ? (size_t)count * (rule->square ? count : 1) * rule->item : rule->item;
        if (!e->ptr || !e->want) continue;
        nested_read(e);
        used++;
    }
    return used;
}

/* The same for a call of NVKMS (NvKmsIoctlParams.cmd): a pointer whose NvBool says it is not used is left alone. */
static int nvkms_before(uint32_t cmd, const unsigned char *params, size_t n, struct nested *list) {
    int used = 0;
    for (size_t i = 0; i < sizeof NVKMS / sizeof *NVKMS && used < NVKMS_PTRS; i++) {
        const struct nvkms_rule *rule = &NVKMS[i];
        if (rule->cmd != cmd || n < rule->ptr + 8u || n < (size_t)rule->count_at + rule->count_size) continue;
        if (rule->used != 0xffffffffu && (n <= rule->used || !params[rule->used])) continue;
        struct nested *e = &list[used];
        memset(e, 0, sizeof *e);
        e->at = rule->ptr;
        e->of = -1;
        memcpy(&e->ptr, params + e->at, 8);
        uint32_t count = 0;
        memcpy(&count, params + rule->count_at, rule->count_size);
        e->want = rule->count_size ? (size_t)count * rule->item : rule->item;
        if (!e->ptr || !e->want) continue;
        nested_read(e);
        int parent = used++;
        if (cmd != NVKMS_FLIP) continue;
        for (size_t item = 0; item + rule->item <= list[parent].in_n; item += rule->item)
            for (size_t h = 0; h < sizeof NVKMS_FLIP_HEAD / sizeof *NVKMS_FLIP_HEAD && used < NVKMS_PTRS; h++) {
                const unsigned char *head = list[parent].in + item;
                struct nested *in = &list[used];
                if (!head[NVKMS_FLIP_HEAD[h].used]) continue;
                memset(in, 0, sizeof *in);
                in->at = (unsigned)(item + NVKMS_FLIP_HEAD[h].ptr);
                in->of = parent;
                memcpy(&in->ptr, head + NVKMS_FLIP_HEAD[h].ptr, 8);
                in->want = NVKMS_FLIP_HEAD[h].size;
                if (!in->ptr) continue;
                nested_read(in);
                used++;
            }
    }
    return used;
}

static void hex(const unsigned char *b, size_t n) {
    static const char digit[] = "0123456789abcdef";
    char text[1024];
    while (n) {
        size_t part = n < sizeof text / 2 ? n : sizeof text / 2;
        for (size_t i = 0; i < part; i++) {
            text[2 * i] = digit[b[i] >> 4];
            text[2 * i + 1] = digit[b[i] & 15];
        }
        fwrite(text, 1, 2 * part, out);
        b += part;
        n -= part;
    }
}

static void json_str(const char *s) {
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        if (*p == '"' || *p == '\\') {
            fputc('\\', out);
            fputc(*p, out);
        } else if (*p < 0x20) {
            fprintf(out, "\\u%04x", *p);
        } else {
            fputc(*p, out);
        }
    }
}

int ioctl(int fd, unsigned long req, ...) {
    int saved_errno = errno;
    va_list ap;
    va_start(ap, req);
    void *arg = va_arg(ap, void *);
    va_end(ap);

    pthread_once(&ioctl_once, resolve_real_ioctl);
    if (!real_ioctl) {
        errno = ENOSYS;
        return -1;
    }

    char dev[128];
    if (busy || !nv_file(fd, dev)) {
        errno = saved_errno;
        return real_ioctl(fd, req, arg);
    }
    busy = 1;

    pthread_once(&out_once, open_capture_out);
    unsigned type = (req >> 8) & 0xff, nr = req & 0xff;
    size_t size = (req >> 16) & 0x3fff;
    int is_rm = type == 'F';
    int is_drm = type == 'd';
    int is_nvkms = type == 'm';
    int is_uvm = uvm_abi && (strcmp(dev, "/dev/nvidia-uvm") == 0 ||
                             strcmp(dev, "/dev/nvidia-rs-uvm") == 0);
    struct uvm_layout uvm = is_uvm ? uvm_layout_for(req) : (struct uvm_layout){0, 0, 0};
    /* The size of the struct: from the table for UVM, from the request number for the others; else 512 bytes, marked. */
    int sized = uvm.size || is_rm || is_drm || is_nvkms;
    size_t cap = uvm.size ? uvm.size : (sized ? size : 512);

    unsigned char *top_in = out ? malloc(cap + 1) : NULL, *top_out = out ? malloc(cap + 1) : NULL;
    unsigned char *pin = NULL, *pout = NULL;
    size_t top_in_n = 0, plen = 0, pin_n = 0;
    uint64_t pptr = 0, req_plen = 0;
    int param_alloc_failed = 0;
    struct nested lists[NVKMS_PTRS];
    int nested_n = 0, by_class = 0;
    struct { uint64_t ptr; unsigned at; size_t in_n; unsigned char in[BLIND_BYTES]; } extra[BLIND_PTRS];
    size_t extra_at[64];
    int extra_n = 0, unfollowed_n = 0;
    if (top_in && top_out) {
        top_in_n = safe_read(arg, top_in, cap);
        if (is_rm && (nr == 0x2a || nr == 0x2b)) {
            uint32_t l = 0;
            if (nr == 0x2a && top_in_n >= 28) {
                memcpy(&pptr, top_in + 16, 8);
                memcpy(&l, top_in + 24, 4);
            } else if (nr == 0x2b && size >= 48 && top_in_n >= 36) {
                memcpy(&pptr, top_in + 16, 8);
                memcpy(&l, top_in + 32, 4);
            } else if (nr == 0x2b && size < 48 && top_in_n >= 28) {
                memcpy(&pptr, top_in + 16, 8);
                memcpy(&l, top_in + 24, 4);
            }
            if (nr == 0x2b && !l && pptr && top_in_n >= 16) {
                uint32_t class;
                memcpy(&class, top_in + 12, sizeof class);
                /* A zero paramsSize lets RM choose the class's fixed layout. */
                if (uvm_abi == 580)
                    by_class = (l = class_size(class)) != 0;
                else if (class == 0x05 || class == 0x79)
                    l = RM_ALLOC_EVENT_PARAMS;
                /* CUDA 580 sends NV_MEMORY_ALLOCATION_PARAMS this way. */
                else if (class == 0x40 && size == 48)
                    l = 128;
            }
            if (pptr != 0)
                req_plen = l;
        } else if (((is_nvkms && nr == 0) || (is_rm && nr == 0xd3)) && top_in_n >= 16) { /* {cmd, size, address} */
            uint32_t l = 0;
            memcpy(&l, top_in + 4, 4);
            memcpy(&pptr, top_in + 8, 8);
            if (pptr != 0)
                req_plen = l;
        } else if (is_drm && (nr == 0x41 || nr == 0x49 || nr == 0x4d || nr == 0x54) && top_in_n >= 24) {
            uint64_t l = 0;
            memcpy(&pptr, top_in + 8, 8);
            memcpy(&l, top_in + 16, 8);
            if (pptr != 0)
                req_plen = l;
        }
        if (req_plen > 0) {
            plen = req_plen > MAX_PARAM_BYTES ? MAX_PARAM_BYTES : (size_t)req_plen;
            pin = malloc(plen);
            pout = malloc(plen);
            if (pin && pout) {
                pin_n = safe_read((void *)(uintptr_t)pptr, pin, plen);
                if (is_rm && nr == 0x2a) {
                    uint32_t cmd;
                    memcpy(&cmd, top_in + 8, 4);
                    nested_n = nested_before(cmd, pin, pin_n, lists);
                } else if (is_nvkms && nr == 0) {
                    uint32_t cmd;
                    memcpy(&cmd, top_in, 4);
                    nested_n = nvkms_before(cmd, pin, pin_n, lists);
                }
            } else {
                free(pin);
                free(pout);
                pin = pout = NULL;
                plen = 0;
                param_alloc_failed = 1;
            }
        }
        /* Words that look like an address of the program and belong to no list. */
        if ((is_rm || is_nvkms) && uvm_abi == 580) {
            for (size_t o = 0; o + 8 <= pin_n && o < 4096 && unfollowed_n < 64; o += 8) {
                uint64_t word;
                int known = 0;
                memcpy(&word, pin + o, 8);
                if (word < 0x500000000000 || word >= 0x800000000000) continue;
                for (int k = 0; k < nested_n; k++) known |= lists[k].of < 0 && lists[k].at == o;
                if (known) continue;
                extra_at[unfollowed_n++] = o;
                if (blind && extra_n < BLIND_PTRS) {
                    extra[extra_n].at = (unsigned)o;
                    extra[extra_n].ptr = word;
                    extra[extra_n].in_n = safe_read((void *)(uintptr_t)word, extra[extra_n].in, BLIND_BYTES);
                    if (extra[extra_n].in_n) extra_n++;
                }
            }
        }
    }

    busy = 0; /* a signal handler during the call is a call of the program */
    errno = saved_errno;
    long long t0 = now();
    int rc = real_ioctl(fd, req, arg);
    int err = errno;
    long long t1 = now();
    busy = 1;

    if (out) {
        size_t top_out_n = top_in && top_out ? safe_read(arg, top_out, cap) : 0;
        size_t pout_n = plen ? safe_read((void *)(uintptr_t)pptr, pout, plen) : 0;
        int param_truncated = param_alloc_failed ||
            (req_plen > 0 && (req_plen > MAX_PARAM_BYTES || pin_n < req_plen || pout_n < req_plen));
        int cancel = record_begin(t0, t1);
        fprintf(out, ",\"dev\":\"");
        json_str(dev);
        fprintf(out, "\",\"fd\":%d,\"request\":\"0x%lx\",\"nr\":\"0x%x\",\"rc\":%d,\"errno\":%d,\"in\":\"",
                fd, req, nr, rc, rc < 0 ? err : 0);
        hex(top_in, top_in_n);
        fprintf(out, "\",\"out\":\"");
        hex(top_out, top_out_n);
        fprintf(out, "\"");
        if (!sized || top_in_n < cap)
            fprintf(out, ",\"top_size\":%zu", sized ? cap : 0);
        /* 620 has another layout for the range groups (0x17, 0x18). */
        if (uvm.status && rc == 0 && uvm.status + 4u <= top_out_n && !(uvm_abi == 620 && (req == 0x17 || req == 0x18))) {
            uint32_t status;
            memcpy(&status, top_out + uvm.status, sizeof status);
            fprintf(out, ",\"rm_status\":%u", status);
        }
        for (int k = 0; k < nested_n; k++) {
            struct nested *e = &lists[k];
            size_t out_n = e->keep ? safe_read((void *)(uintptr_t)e->ptr, e->out, e->keep) : 0;
            fprintf(out, "%s{\"at\":%u,\"size\":%zu,", k ? "," : ",\"nested\":[", e->at, e->want);
            if (e->of >= 0) fprintf(out, "\"of\":%d,", e->of);
            fprintf(out, "\"in\":\"");
            hex(e->in, e->in_n);
            fprintf(out, "\",\"out\":\"");
            hex(e->out, out_n);
            fprintf(out, "\"%s}%s", e->in_n < e->want || out_n < e->want ? ",\"cut\":true" : "", k + 1 == nested_n ? "]" : "");
        }
        for (int k = 0; k < unfollowed_n; k++) fprintf(out, "%s%zu", k ? "," : ",\"unfollowed\":[", extra_at[k]);
        if (unfollowed_n) fprintf(out, "]");
        for (int k = 0; k < extra_n; k++) {
            unsigned char after[BLIND_BYTES];
            size_t got = safe_read((void *)(uintptr_t)extra[k].ptr, after, BLIND_BYTES);
            fprintf(out, "%s{\"at\":%u,\"in\":\"", k ? "," : ",\"blind\":[", extra[k].at);
            hex(extra[k].in, extra[k].in_n);
            fprintf(out, "\",\"out\":\"");
            hex(after, got);
            fprintf(out, "\"}%s", k + 1 == extra_n ? "]" : "");
        }
        if (is_rm && nr == 0x2b && uvm_abi == 580 && pptr && (by_class || !plen))
            fprintf(out, ",\"param_source\":\"%s\"", by_class ? "class" : "unknown class, not read");
        if (plen || param_truncated) {
            fprintf(out, ",\"pin\":\"");
            if (pin_n) hex(pin, pin_n);
            fprintf(out, "\",\"pout\":\"");
            if (pout_n) hex(pout, pout_n);
            fprintf(out, "\"");
            if (param_truncated) {
                fprintf(out,
                        ",\"param_truncated\":true,\"param_size\":%" PRIu64
                        ",\"param_kept_in\":%zu,\"param_kept_out\":%zu",
                        req_plen, pin_n, pout_n);
            }
        }
        record_end(cancel);
        if (is_rm && rc == 0 && push_dir) track_objects(nr, top_out, top_out_n);
    }
    free(top_in);
    free(top_out);
    free(pin);
    free(pout);
    for (int k = 0; k < nested_n; k++) {
        free(lists[k].in);
        free(lists[k].out);
    }
    busy = 0;
    errno = err;
    return rc;
}

/* Where the files of the driver are mapped now, to know which munmap and which fixed mapping concern them. */
enum { POLL_FDS = 32, POLL_LIMIT = 10000 };
/* class, handle, offset: of the memory object behind the mapping (0 = not known); pid: the process that made it. */
static struct map { uintptr_t start, end; char dev[64]; uint32_t class, handle; uint64_t offset; int prot; pid_t pid; } maps[MAPS];
static size_t map_count;
static int maps_full;

static size_t pages(size_t n) {
    size_t page = (size_t)sysconf(_SC_PAGESIZE);
    return (n + page - 1) & ~(page - 1);
}

static void map_add(uintptr_t start, uintptr_t end, const struct map *as) { /* with maps_lock */
    if (start >= end) return;
    if (map_count == MAPS) {
        maps_full = 1;
        return;
    }
    struct map m = *as;
    m.offset += start - as->start;
    m.start = start;
    m.end = end;
    maps[map_count++] = m;
}

/* A new mapping of a file of the driver. */
static void map_new(uintptr_t start, size_t length, const char *dev, int fd, int prot) {
    struct map m = {.start = start, .prot = prot, .pid = getpid()};
    snprintf(m.dev, sizeof m.dev, "%.63s", dev);
    pthread_mutex_lock(&maps_lock);
    for (size_t i = 0; i < fd_count; i++)
        if (fd_objects[i].fd == fd && strcmp(dev, "/dev/nvidia-uvm")) {
            m.class = fd_objects[i].class;
            m.handle = fd_objects[i].handle;
            m.offset = fd_objects[i].offset;
        }
    map_add(start, start + pages(length), &m);
    pthread_mutex_unlock(&maps_lock);
}

/* The file that is mapped somewhere in [start, start + length); with `drop` the range is then no longer mapped. */
static int map_find(uintptr_t start, size_t length, int drop, struct map *found_map) {
    if (!__atomic_load_n(&map_count, __ATOMIC_RELAXED)) return 0;
    int found = 0;
    uintptr_t end = start + pages(length);
    pthread_mutex_lock(&maps_lock);
    for (size_t i = 0; i < map_count;) {
        struct map m = maps[i];
        if (m.end <= start || m.start >= end) {
            i++;
            continue;
        }
        found = 1;
        if (found_map) *found_map = m;
        if (!drop) break;
        maps[i] = maps[--map_count];
        map_add(m.start, start < m.end ? start : m.end, &m); /* what stays before and after: neither overlaps again */
        map_add(end, m.end, &m);
    }
    pthread_mutex_unlock(&maps_lock);
    return found;
}

/* Command memory: the copies of NV_CAPTURE_PUSH. */
enum { SNAP_MAX = 64 << 20, SNAP_TOTAL = 512 << 20, SNAP_CHUNK = 1 << 20 };

static void snapshot_one(const struct map *m, const char *reason) { /* with maps_lock: nobody unmaps meanwhile */
    static unsigned number;
    static size_t total;
    size_t length = m->end - m->start, want = length > SNAP_MAX ? SNAP_MAX : length, kept = 0;
    const char *skipped = NULL;
    char name[64] = "", path[4096];
    if (m->pid != getpid()) return; /* a forked child: the driver's mapping may not be there */
    if (m->class != 0x3e && m->class != 0x40 && m->class != 0x71) skipped = "not a memory object";
    else if (!(m->prot & PROT_READ)) skipped = "not readable";
    else if (total + want > SNAP_TOTAL) skipped = "total limit";
    if (!skipped) {
        snprintf(name, sizeof name, "%ld-%u.bin", (long)getpid(), number++);
        snprintf(path, sizeof path, "%s/%s", push_dir, name);
        FILE *f = fopen(path, "wxe");
        unsigned char *copy = malloc(SNAP_CHUNK);
        while (f && copy && kept < want) {
            size_t n = want - kept < SNAP_CHUNK ? want - kept : SNAP_CHUNK, got = n;
            /* Video memory is an I/O mapping, which the checked read cannot reach: the program's own way, a plain load. */
            if (m->class == 0x40) memcpy(copy, (const void *)(m->start + kept), n);
            else got = safe_read((const void *)(m->start + kept), copy, n);
            if (fwrite(copy, 1, got, f) != got) break;
            kept += got;
            if (got < n) break;
        }
        free(copy);
        if (!f || fclose(f)) skipped = "cannot write";
        total += kept;
    }
    int cancel = record_begin(now(), now());
    fprintf(out, ",\"call\":\"snapshot\",\"reason\":\"%s\",\"dev\":\"", reason);
    json_str(m->dev);
    fprintf(out, "\",\"addr\":\"0x%" PRIxPTR "\",\"length\":%zu,\"class\":%u,\"handle\":%u,\"offset\":%" PRIu64, m->start, length,
            m->class, m->handle, m->offset);
    if (skipped) fprintf(out, ",\"skipped\":\"%s\"", skipped);
    else fprintf(out, ",\"file\":\"%s\",\"kept\":%zu", name, kept);
    record_end(cancel);
}

/* The mappings that touch [start, start + length), before they are removed. */
static void snapshot_range(uintptr_t start, size_t length, const char *reason) {
    if (!push_dir || !out) return;
    uintptr_t end = start + pages(length);
    int saved = errno, was = busy;
    busy = 1;
    pthread_mutex_lock(&maps_lock);
    for (size_t i = 0; i < map_count; i++)
        if (maps[i].end > start && maps[i].start < end) snapshot_one(&maps[i], reason);
    pthread_mutex_unlock(&maps_lock);
    busy = was;
    errno = saved;
}

static void snapshot_all(const char *reason) {
    if (!push_dir || !out) return;
    int saved = errno, was = busy;
    busy = 1;
    pthread_mutex_lock(&maps_lock);
    for (size_t i = 0; i < map_count; i++) snapshot_one(&maps[i], reason);
    pthread_mutex_unlock(&maps_lock);
    busy = was;
    errno = saved;
}

/* For our own programs: call after the work has finished and before anything is torn down. */
void nvcap_snapshot(void) { snapshot_all("asked"); }

__attribute__((destructor)) static void at_end(void) { snapshot_all("exit"); }

static void event_head(const char *call, long long t0, long long t1, int *cancel) {
    *cancel = record_begin(t0, t1);
    fprintf(out, ",\"call\":\"%s\"", call);
}

static void maps_overflow(void) {
    static int said;
    if (!maps_full || said) return;
    said = 1;
    int cancel;
    event_head("maps_full", now(), now(), &cancel);
    record_end(cancel);
}

void *mmap(void *hint, size_t length, int prot, int flags, int fd, off_t offset) {
    int saved = errno;
    char dev[128] = "";
    struct map over = {0};
    int nv = !busy && !(flags & MAP_ANONYMOUS) && nv_file(fd, dev);
    int fixed = !busy && (flags & MAP_FIXED) && map_find((uintptr_t)hint, length, 0, NULL);
    if (fixed) snapshot_range((uintptr_t)hint, length, "mapped over");
    errno = saved;
    long long t0 = nv || fixed ? now() : 0;
    void *at = real_mmap ? real_mmap(hint, length, prot, flags, fd, offset) : (void *)syscall(SYS_mmap, hint, length, prot, flags, fd, offset);
    int err = errno;
    if (!nv && !fixed) return at;
    busy = 1;
    long long t1 = now();
    if (at != MAP_FAILED) {
        if (fixed) map_find((uintptr_t)hint, length, 1, &over);
        if (nv) map_new((uintptr_t)at, length, dev, fd, prot);
    }
    pthread_once(&out_once, open_capture_out);
    if (out) {
        int cancel;
        event_head("mmap", t0, t1, &cancel);
        fprintf(out, ",\"dev\":\"");
        json_str(nv ? dev : over.dev);
        fprintf(out, "\",\"fd\":%d,\"hint\":\"0x%" PRIxPTR "\",\"addr\":\"0x%" PRIxPTR "\",\"length\":%zu,\"prot\":%d,\"flags\":%d,"
                "\"offset\":\"0x%llx\",\"rc\":%d,\"errno\":%d",
                fd, (uintptr_t)hint, at == MAP_FAILED ? (uintptr_t)0 : (uintptr_t)at, length, prot, flags, (unsigned long long)offset,
                at == MAP_FAILED ? -1 : 0, at == MAP_FAILED ? err : 0);
        if (over.dev[0]) {
            fprintf(out, ",\"over\":\"");
            json_str(over.dev);
            fprintf(out, "\"");
        }
        record_end(cancel);
        maps_overflow();
    }
    busy = 0;
    errno = at == MAP_FAILED ? err : saved;
    return at;
}

void *mmap64(void *hint, size_t length, int prot, int flags, int fd, off_t offset) {
    return mmap(hint, length, prot, flags, fd, offset);
}

int munmap(void *addr, size_t length) {
    int saved = errno;
    struct map was = {0};
    int ours = !busy && map_find((uintptr_t)addr, length, 0, &was);
    if (ours) snapshot_range((uintptr_t)addr, length, "munmap");
    long long t0 = ours ? now() : 0;
    errno = saved;
    int rc = real_munmap ? real_munmap(addr, length) : (int)syscall(SYS_munmap, addr, length);
    int err = errno;
    if (!ours) return rc;
    busy = 1;
    long long t1 = now();
    if (rc == 0) map_find((uintptr_t)addr, length, 1, NULL);
    pthread_once(&out_once, open_capture_out);
    if (out) {
        int cancel;
        event_head("munmap", t0, t1, &cancel);
        fprintf(out, ",\"dev\":\"");
        json_str(was.dev);
        fprintf(out, "\",\"addr\":\"0x%" PRIxPTR "\",\"length\":%zu,\"rc\":%d,\"errno\":%d", (uintptr_t)addr, length, rc, rc ? err : 0);
        record_end(cancel);
        maps_overflow();
    }
    busy = 0;
    errno = err;
    return rc;
}

void *mremap(void *old, size_t old_length, size_t length, int flags, ...) {
    int saved = errno;
    void *target = NULL;
    if (flags & MREMAP_FIXED) {
        va_list ap;
        va_start(ap, flags);
        target = va_arg(ap, void *);
        va_end(ap);
    }
    struct map was = {0};
    int ours = !busy && map_find((uintptr_t)old, old_length ? old_length : 1, 0, &was);
    if (ours) snapshot_range((uintptr_t)old, old_length ? old_length : 1, "mremap");
    long long t0 = ours ? now() : 0;
    errno = saved;
    void *at = real_mremap ? real_mremap(old, old_length, length, flags, target) : (void *)syscall(SYS_mremap, old, old_length, length, flags, target);
    int err = errno;
    if (!ours) return at;
    busy = 1;
    long long t1 = now();
    if (at != MAP_FAILED) {
        if (old_length) map_find((uintptr_t)old, old_length, 1, NULL);
        was.offset += (uintptr_t)old - was.start;
        was.start = (uintptr_t)at;
        pthread_mutex_lock(&maps_lock);
        map_add((uintptr_t)at, (uintptr_t)at + pages(length), &was);
        pthread_mutex_unlock(&maps_lock);
    }
    pthread_once(&out_once, open_capture_out);
    if (out) {
        int cancel;
        event_head("mremap", t0, t1, &cancel);
        fprintf(out, ",\"dev\":\"");
        json_str(was.dev);
        fprintf(out, "\",\"old\":\"0x%" PRIxPTR "\",\"old_length\":%zu,\"addr\":\"0x%" PRIxPTR "\",\"length\":%zu,\"flags\":%d,\"rc\":%d,\"errno\":%d",
                (uintptr_t)old, old_length, at == MAP_FAILED ? (uintptr_t)0 : (uintptr_t)at, length, flags, at == MAP_FAILED ? -1 : 0,
                at == MAP_FAILED ? err : 0);
        record_end(cancel);
        maps_overflow();
    }
    busy = 0;
    errno = at == MAP_FAILED ? err : saved;
    return at;
}

/* The descriptors of a poll, if one of them is a file of the driver. The array is read with a checked read, before the real call. */
struct poll_set { size_t n, total; struct pollfd fd[POLL_FDS]; char dev[POLL_FDS][64]; };

static int poll_before(uintptr_t fds, nfds_t n, struct poll_set *set) { /* an address: the C library declares the array as written only */
    int nv = 0;
    set->total = n;
    set->n = safe_read((const void *)fds, set->fd, (n < POLL_FDS ? n : POLL_FDS) * sizeof set->fd[0]) / sizeof set->fd[0];
    for (size_t i = 0; i < set->n; i++) {
        char dev[128];
        int ours = nv_file(set->fd[i].fd, dev);
        nv |= ours;
        if (!ours && dev[0] == '/') strcpy(dev, "file"); /* the program's own files are not named */
        snprintf(set->dev[i], sizeof set->dev[i], "%.63s", dev);
    }
    return nv;
}

static void poll_record(const struct pollfd *fds, const struct poll_set *set, long long timeout_ns, int rc, int err, long long t0, long long t1) {
    static unsigned count;
    pthread_once(&out_once, open_capture_out);
    if (!out) return;
    unsigned number = __atomic_fetch_add(&count, 1, __ATOMIC_RELAXED);
    if (number > POLL_LIMIT) return;
    int cancel;
    if (number == POLL_LIMIT) {
        event_head("poll_limit", t0, t1, &cancel);
        record_end(cancel);
        return;
    }
    struct pollfd after[POLL_FDS];
    size_t have = safe_read(fds, after, set->n * sizeof *fds) / sizeof *fds;
    event_head("poll", t0, t1, &cancel);
    fprintf(out, ",\"timeout_ns\":%lld,\"rc\":%d,\"errno\":%d,\"nfds\":%zu,\"fds\":[", timeout_ns, rc, rc < 0 ? err : 0, set->total);
    for (size_t i = 0; i < set->n; i++) {
        fprintf(out, "%s{\"fd\":%d,\"dev\":\"", i ? "," : "", set->fd[i].fd);
        json_str(set->dev[i]);
        fprintf(out, "\",\"events\":%d,\"revents\":%d}", set->fd[i].events, i < have ? after[i].revents : 0);
    }
    fprintf(out, "]");
    if (set->total > set->n) fprintf(out, ",\"fds_cut\":true");
    record_end(cancel);
}

int poll(struct pollfd *fds, nfds_t n, int timeout) {
    int saved = errno;
    struct poll_set set;
    int nv = !busy && n && poll_before((uintptr_t)fds, n, &set);
    errno = saved;
    long long t0 = nv ? now() : 0;
    int rc = real_poll ? real_poll(fds, n, timeout) : (int)syscall(SYS_poll, fds, n, timeout);
    int err = errno;
    if (!nv) return rc;
    busy = 1;
    poll_record(fds, &set, timeout < 0 ? -1 : timeout * 1000000LL, rc, err, t0, now());
    busy = 0;
    errno = err;
    return rc;
}

int ppoll(struct pollfd *fds, nfds_t n, const struct timespec *timeout, const sigset_t *mask) {
    int saved = errno;
    struct poll_set set;
    struct timespec limit;
    int nv = !busy && n && poll_before((uintptr_t)fds, n, &set);
    long long timeout_ns = nv && safe_read(timeout, &limit, sizeof limit) == sizeof limit ? limit.tv_sec * 1000000000LL + limit.tv_nsec : -1;
    if (!real_ppoll) real_ppoll = dlsym(RTLD_NEXT, "ppoll"); /* a call before the constructor */
    if (!real_ppoll) {
        errno = ENOSYS;
        return -1;
    }
    errno = saved;
    long long t0 = nv ? now() : 0;
    int rc = real_ppoll(fds, n, timeout, mask);
    int err = errno;
    if (!nv) return rc;
    busy = 1;
    poll_record(fds, &set, timeout_ns, rc, err, t0, now());
    busy = 0;
    errno = err;
    return rc;
}
