// A program to try the recorder. fake_client LOG SCRIPT: sends the calls of SCRIPT to fake_device.c and logs what comes back.
// SCRIPT: per call "u32 length of dev, dev, i64 request, i32 rc, i32 errno, i32 number of parts", per part "u64 address, u32 size, bytes before, bytes after".
// The first part is the argument of the ioctl. All addresses lie in one block at a fixed place, so two runs are equal byte for byte.
// fake_client events LOG: the mmaps and polls of `events` below. fake_client fork N: a parent and its forked child make N calls each.
// fake_client threads N: N calls in each of 4 threads. fake_client time N: nanoseconds per call of N small and N large calls.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "fake.h"

static int fd;
static unsigned rounds;

static void get(FILE *f, void *p, size_t n) {
    if (n && fread(p, 1, n, f) != n) exit(3);
}

static void *many(void *arg) {
    unsigned char top[32] = {0}, params[4096] = {0};
    void *p = params;
    uint32_t cmd = 0x20800102, size = (uint32_t)(uintptr_t)arg;
    memcpy(top + 8, &cmd, 4);
    memcpy(top + 16, &p, 8);
    memcpy(top + 24, &size, 4);
    for (unsigned i = 0; i < rounds; i++) ioctl(fd, 0xc020462aUL, top);
    return NULL;
}

static void answer(int rc, int err, void *at) {
    fake_next_event = (struct fake_event){.on = 1, .rc = rc, .err = err, .at = at};
}

static void said(const char *what, long long result) {
    fprintf(fake_log, "program %s %llx %d\n", what, (unsigned long long)result, errno);
    errno = 7;
}

/* Mappings and polls on descriptors of the fake device. No address is ever used. */
static void events(void) {
    char *uvm = (char *)0x7f0000000000, *bar = (char *)0x7f1000000000, *moved = (char *)0x7f2000000000, *none = (char *)0x600000000000;
    errno = 7;
    answer(0, 0, uvm);
    said("mmap", (long long)mmap(uvm, 0x200000, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_FIXED, FAKE_UVM, (off_t)(uintptr_t)uvm));
    answer(0, 0, bar);
    said("mmap", (long long)mmap64(NULL, 5000, PROT_READ, MAP_SHARED, FAKE_GPU, 0x1000));
    answer(0, 0, none);
    said("mmap", (long long)mmap(NULL, 4096, PROT_READ, MAP_PRIVATE, FAKE_FILE, 0));                                    /* not the driver's */
    answer(0, 0, uvm + 0x100000);
    said("mmap", (long long)mmap(uvm + 0x100000, 0x1000, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0)); /* over the first */
    answer(0, 0, NULL);
    said("munmap", munmap(uvm + 0x100000, 0x1000));                                                                     /* anonymous now */
    answer(0, 0, NULL);
    said("munmap", munmap(uvm + 0x101000, 0x1000));
    answer(0, 0, NULL);
    said("munmap", munmap(none, 0x1000));
    answer(0, ENOMEM, NULL);
    said("mmap", (long long)mmap(NULL, 0x3000, PROT_READ, MAP_SHARED, FAKE_CTL, 0));
    answer(0, 0, moved);
    said("mremap", (long long)mremap(bar, 0x2000, 0x4000, MREMAP_MAYMOVE));
    answer(0, 0, NULL);
    said("munmap", munmap(bar, 0x1000));                                                                                /* moved away */
    answer(0, 0, NULL);
    said("munmap", munmap(moved, 0x4000));

    struct pollfd fds[3] = {{FAKE_CTL, POLLIN, 0}, {FAKE_EVENT, POLLIN, 0}, {FAKE_FILE, POLLOUT, 0}};
    answer(1, 0, NULL);
    fake_next_event.revents[1] = POLLIN;
    said("poll", poll(fds, 2, 100));
    said("revents", fds[0].revents << 16 | fds[1].revents);
    answer(1, 0, NULL);
    said("poll", poll(fds + 1, 2, 0));                                                                                  /* no file of the driver */
    answer(0, 0, NULL);
    struct timespec limit = {2, 5};
    said("ppoll", ppoll(fds, 1, &limit, NULL));
    answer(-1, EINTR, NULL);
    said("poll", poll(fds, 3, -1));
    answer(-1, EFAULT, NULL);
    said("poll", poll((struct pollfd *)(uintptr_t)0x10, 0, 0));
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    fd = open("/dev/null", O_RDWR);
    if (!strcmp(argv[1], "events")) {
        fake_log = fopen(argv[2], "w");
        if (!fake_log) return 4;
        events();
        return fclose(fake_log);
    }
    if (!strcmp(argv[1], "fork")) {
        strcpy(fake_next.dev, "/dev/nvidiactl");
        rounds = 1;
        many((void *)16); /* the output file is open before the fork */
        rounds = (unsigned)atoi(argv[2]);
        pid_t child = fork();
        many((void *)4096);
        if (!child) _exit(0);
        int status = 0;
        return child < 0 || waitpid(child, &status, 0) != child || status;
    }
    if (!strcmp(argv[1], "threads") || !strcmp(argv[1], "time")) {
        strcpy(fake_next.dev, "/dev/nvidiactl");
        rounds = (unsigned)atoi(argv[2]);
        many((void *)16);
        if (argv[1][1] == 'h') {
            pthread_t t[4];
            for (int i = 0; i < 4; i++) pthread_create(&t[i], NULL, many, (void *)(uintptr_t)(64 << i));
            for (int i = 0; i < 4; i++) pthread_join(t[i], NULL);
            return 0;
        }
        for (uintptr_t size = 16; size <= 4096; size *= 16) {
            struct timespec a, b;
            clock_gettime(CLOCK_MONOTONIC, &a);
            many((void *)size);
            clock_gettime(CLOCK_MONOTONIC, &b);
            printf("%lu %.0f\n", size, ((b.tv_sec - a.tv_sec) * 1e9 + (b.tv_nsec - a.tv_nsec)) / rounds);
        }
        return 0;
    }
    fake_log = fopen(argv[1], "w");
    FILE *f = fopen(argv[2], "rb");
    if (!fake_log || !f || mmap((void *)0x700000000000, 1 << 24, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0) == MAP_FAILED)
        return 4;
    uint32_t len;
    while (fread(&len, 4, 1, f) == 1) {
        int64_t req;
        memset(&fake_next, 0, sizeof fake_next);
        get(f, fake_next.dev, len);
        get(f, &req, 8);
        get(f, &fake_next.rc, 4);
        get(f, &fake_next.err, 4);
        get(f, &fake_next.n, 4);
        for (int i = 0; i < fake_next.n; i++) {
            struct fake_part *p = &fake_next.part[i];
            uint64_t at;
            uint32_t size;
            get(f, &at, 8);
            get(f, &size, 4);
            unsigned char *reply = malloc(size + 1);
            p->at = (unsigned char *)(uintptr_t)at, p->size = size, p->reply = reply;
            get(f, p->at, size);
            get(f, reply, size);
        }
        errno = 7;
        int rc = ioctl(fd, (unsigned long)req, fake_next.part[0].at);
        fprintf(fake_log, "program %d %d", rc, errno);
        for (int i = 0; i < fake_next.n; i++) {
            fprintf(fake_log, " ");
            for (size_t k = 0; k < fake_next.part[i].size; k++) fprintf(fake_log, "%02x", fake_next.part[i].at[k]);
            free((void *)fake_next.part[i].reply);
        }
        fprintf(fake_log, "\n");
    }
    return fclose(fake_log);
}
