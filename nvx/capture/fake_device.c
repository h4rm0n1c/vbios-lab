// A device to try the recorder without a GPU: answers the ioctls, mappings and polls of fake_client.c with prepared replies
// and logs what it was given. No GPU, no kernel module.
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>
#include "fake.h"

struct fake_call fake_next;
FILE *fake_log;

static uint64_t hash(uint64_t h, const void *p, size_t n) {
    for (const unsigned char *b = p; n--; b++) h = (h ^ *b) * 0x100000001b3;
    return h;
}

struct fake_event fake_next_event;
static const char *const fake_fds[] = {"/dev/nvidiactl", "/dev/nvidia-uvm", "/dev/nvidia0", "anon_inode:[eventfd]", "/tmp/a-file"};

ssize_t readlink(const char *path, char *buf, size_t n) {
    const char *number = strrchr(path, '/');
    int fd = number ? atoi(number + 1) : -1;
    const char *dev = fd >= FAKE_CTL && fd <= FAKE_FILE ? fake_fds[fd - FAKE_CTL] : fake_next.dev;
    size_t have = strlen(dev);
    if (have > n) have = n;
    memcpy(buf, dev, have);
    return (ssize_t)have;
}

/* 1 if the test prepared this call; it is logged, and `errno` is the prepared one. */
static int prepared(const char *what, unsigned long long a, unsigned long long b, unsigned long long c, unsigned long long d) {
    if (!fake_next_event.on) return 0;
    fake_next_event.on = 0;
    if (fake_log) fprintf(fake_log, "driver %s %llx %llx %llx %llx %d\n", what, a, b, c, d, errno);
    if (fake_next_event.err) errno = fake_next_event.err;
    return 1;
}

void *mmap(void *hint, size_t length, int prot, int flags, int fd, off_t offset) {
    if (!prepared("mmap", (uintptr_t)hint, length, (unsigned)prot | (unsigned long long)flags << 8, (unsigned long long)offset + (unsigned)fd))
        return (void *)syscall(SYS_mmap, hint, length, prot, flags, fd, offset);
    return fake_next_event.err ? MAP_FAILED : fake_next_event.at;
}

int munmap(void *addr, size_t length) {
    if (!prepared("munmap", (uintptr_t)addr, length, 0, 0)) return (int)syscall(SYS_munmap, addr, length);
    return fake_next_event.rc;
}

void *mremap(void *old, size_t old_length, size_t length, int flags, ...) {
    if (!prepared("mremap", (uintptr_t)old, old_length, length, (unsigned)flags))
        return (void *)syscall(SYS_mremap, old, old_length, length, flags, NULL);
    return fake_next_event.err ? MAP_FAILED : fake_next_event.at;
}

void *mmap64(void *hint, size_t length, int prot, int flags, int fd, off_t offset) {
    return mmap(hint, length, prot, flags, fd, offset);
}

static int fake_poll(struct pollfd *fds, nfds_t n) {
    for (nfds_t i = 0; i < n && i < 64; i++) fds[i].revents = fake_next_event.revents[i];
    return fake_next_event.rc;
}

int poll(struct pollfd *fds, nfds_t n, int timeout) {
    if (!prepared("poll", n, (unsigned)timeout, 0, 0)) return (int)syscall(SYS_poll, fds, n, timeout);
    return fake_poll(fds, n);
}

int ppoll(struct pollfd *fds, nfds_t n, const struct timespec *timeout, const sigset_t *mask) {
    (void)mask;
    if (!prepared("ppoll", n, timeout != NULL, 0, 0)) return (int)syscall(SYS_poll, fds, n, 0);
    return fake_poll(fds, n);
}

int ioctl(int fd, unsigned long req, ...) {
    va_list ap;
    va_start(ap, req);
    unsigned char *top = va_arg(ap, void *);
    va_end(ap);
    uint64_t h = hash(hash(hash(0xcbf29ce484222325, &fd, sizeof fd), &req, sizeof req), &errno, sizeof errno);
    if (fake_log) {
        for (int i = 0; i < fake_next.n; i++) h = hash(h, fake_next.part[i].at, fake_next.part[i].size);
        fprintf(fake_log, "driver %p %016lx\n", (void *)top, h);
    }
    for (int i = 0; i < fake_next.n; i++) memcpy(fake_next.part[i].at, fake_next.part[i].reply, fake_next.part[i].size);
    errno = fake_next.err;
    return fake_next.rc;
}
