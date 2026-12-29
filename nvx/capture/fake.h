struct fake_part { unsigned char *at; const unsigned char *reply; size_t size; };
struct fake_call { char dev[64]; int rc, err, n; struct fake_part part[8]; };
extern struct fake_call fake_next;
extern FILE *fake_log;
/* The next mmap, munmap, mremap or poll that the device answers itself; `on` 0: it goes to the kernel. */
struct fake_event { int on, rc, err; void *at; short revents[64]; };
extern struct fake_event fake_next_event;
/* Descriptors from this number on are not open: the device says what they are (fake_fds in fake_device.c). */
enum { FAKE_CTL = 1000, FAKE_UVM, FAKE_GPU, FAKE_EVENT, FAKE_FILE };
