/* Follow every VBIOS byte through a recording of the stock driver.
 *
 *   follow scan RECORDING ROM CONFIG             the ROM bytes that the driver read, one offset per line
 *   follow run RECORDING ROM CODE CONFIG OUT     OUT.ends, OUT.uses, OUT.bytes, OUT.leads, OUT.ran
 *
 * Each ROM byte that was read gets a label. Registers, flags and memory cells hold sets of labels. The recording gives the
 * registers at the start of each block and the address and value of each memory access, so nothing is guessed: the code is only
 * decoded to see which operand goes where. SETWORDS (compile time) is the number of 64-bit words of a set.
 */
#define _GNU_SOURCE
#include <capstone/capstone.h>
#include <dirent.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
#ifndef SETWORDS
#define SETWORDS 1
#endif
#define ROM_MAX 0x40000
#ifndef CUT
#define CUT ROM_MAX
#endif
#ifndef HIGH
#define HIGH RDX
#endif
#define MAX_EVENTS 65536
#define MMIO 0x7000000000ULL      /* where the recorder puts the registers of the card */
#define MMIO_SIZE 0x10000000ULL
#define CONTROL_REACH 24          /* instructions after a branch that still count as "under" it */
#define POINTER_MIX 16            /* a pointer may be a sum of this many bytes at most */
#define POINTER_BLOCKS 10000      /* and must be used within this many blocks */

typedef uint64_t u64;
typedef struct { u64 w[SETWORDS]; int some; } Set;
typedef struct { u64 a, b; char name[64]; } Area;
typedef struct { u64 a; char name[64]; int helper; } Func;
typedef struct { int kind; u64 a, v; uint8_t n; uint32_t len; int used; } Event;
typedef struct { u64 pc, reg[16]; } Block;
typedef struct { u64 addr; Set *set; int direct, read; } Cell;
typedef struct { int label, kind, fn, size, copied, mixed; u64 pc, value, lo, hi, count; char dest[80], op[16]; } End;
typedef struct { int label, kind, fn; u64 pc, count; char op[16]; } Use;
typedef struct { u64 ret, opened; int n; struct { u64 off; Set set; } arg[12]; } Pointer;
typedef struct { cs_insn in; cs_detail detail; unsigned is; } Insn;
typedef struct { u64 pc; Insn *v; int n; } Code;

enum { RAX, RBX, RCX, RDX, RSI, RDI, RBP, RSP, R8, R9 };
enum { E_BRANCH, E_STORE, E_REGISTER, E_CHOOSES, E_ARGUMENT, E_RETURN, E_UNDER, E_COMPUTE, E_TABLE };
enum { U_MOVE, U_STORE, U_COMPARE, U_BRANCH, U_ARITHMETIC, U_ADDRESS, U_CALL, U_RETURN, U_BIT, U_SETCC, U_CMOV };
static const char *end_names[] = {"branch", "field store", "register write", "chooses", "call argument", "return value",
                                  "set under a branch on", "computation", "leads to table"};
static const char *use_names[] = {"move", "store", "compare", "branch", "arithmetic", "address", "call", "return", "bit-test",
                                  "setcc", "cmovcc"};
enum { COMPARE = 1, ARITH = 2, MOVE = 4, PLAIN = 8, PUSH = 16, POP = 32, LEA = 64, SETCC = 128, CMOV = 256, BIT = 512,
       MOVS = 1024, STOS = 2048, LODS = 4096, REP = 8192, CALL = 16384, RET = 32768, JUMP = 65536, JCC = 1 << 17, WIDE = 1 << 18 };

static Area image[8], object[10000]; static int nimage, nobject;
static Func func[100000]; static int nfunc; static unsigned char *ran;
static unsigned char *code; static u64 code_base, code_len; static size_t rom_len;
static int label_of[ROM_MAX], offset_of[ROM_MAX + 1], nlabel;
static struct { u64 copies, reads, unread; } stat[ROM_MAX + 1];
static u64 leads[ROM_MAX + 1][16];
static Set reg_set[16], flag_set, control_set; static u64 reg[16]; static int reg_direct[16], reg_root[X86_REG_ENDING];
static Cell *cells; static const size_t cell_cap = 1 << 22;
static struct { u64 a; int32_t at; } *object_memo;
static End *ends; static size_t nend, end_room; static Use *uses; static size_t nuse, use_room;
static uint32_t *end_slot, *use_slot; static size_t end_cap = 1 << 23, use_cap = 1 << 23;
static Event event[MAX_EVENTS]; static int nevent; static u64 nblock, control_age; static int control_fn = -1;
static Pointer pointer[256]; static int npointer;
static csh cs; static Code *decoded; static const size_t code_cap = 1 << 18;

static void die(const char *what, const char *arg) { fprintf(stderr, "follow: %s %s\n", what, arg); exit(2); }
static void *grow(void *p, size_t n, size_t *room, size_t size) {
    if (n < *room) return p;
    *room = *room ? *room * 2 : 65536;
    if (!(p = realloc(p, *room * size))) die("no memory", "");
    return p;
}
static u64 mix(u64 x) {
    x ^= x >> 30; x *= 0xbf58476d1ce4e5b9ULL; x ^= x >> 27; x *= 0x94d049bb133111ebULL;
    return x ^ x >> 31;
}

/* ---- sets of labels ---- */
static void clear(Set *s) { if (s->some) memset(s, 0, sizeof *s); }
static void copy(Set *d, const Set *s) { if (s->some) *d = *s; else clear(d); }
static void add(Set *d, const Set *s) {
    if (!s->some) return;
    for (int i = 0; i < SETWORDS; i++) d->w[i] |= s->w[i];
    d->some = 1;
}
static int count(const Set *s) {
    int n = 0;
    if (s->some) for (int i = 0; i < SETWORDS; i++) n += __builtin_popcountll(s->w[i]);
    return n;
}
#define EACH(label, s) for (int w_ = 0; (s)->some && w_ < SETWORDS; w_++) \
        for (u64 x_ = (s)->w[w_]; x_; x_ &= x_ - 1) for (int label = w_ * 64 + __builtin_ctzll(x_) + 1, once_ = 1; once_; once_ = 0)

/* ---- names and places ---- */
static int func_at(u64 pc) {
    int lo = 0, hi = nfunc;
    while (lo < hi) { int m = (lo + hi) / 2; if (func[m].a <= pc) lo = m + 1; else hi = m; }
    return lo - 1;
}
static const char *func_name(int f) { return f >= 0 ? func[f].name : "<unknown>"; }
static int is_helper(int f) { return f >= 0 && func[f].helper; }
static int in_code(u64 a) { return a >= code_base && a < code_base + code_len; }
static int in_image(u64 a, u64 *off) {
    for (int i = 0; i < nimage; i++) if (a >= image[i].a && a < image[i].b) { *off = a - image[i].a; return 1; }
    return 0;
}
static Area *object_at(u64 a) {   /* the first object that holds the address; the answer is kept per address */
    size_t h = mix(a) & (cell_cap - 1);
    if (object_memo[h].a != a || !object_memo[h].at) {
        int i = 0;
        while (i < nobject && !(a >= object[i].a && a < object[i].b)) i++;
        object_memo[h].a = a; object_memo[h].at = i < nobject ? i + 1 : -1;
    }
    return object_memo[h].at > 0 ? &object[object_memo[h].at - 1] : NULL;
}
static int root(unsigned r) { return r < X86_REG_ENDING ? reg_root[r] : -1; }
static void name_registers(void) {
    static const char *names[16][5] = {{"rax", "eax", "ax", "al", "ah"}, {"rbx", "ebx", "bx", "bl", "bh"}, {"rcx", "ecx", "cx", "cl", "ch"},
        {"rdx", "edx", "dx", "dl", "dh"}, {"rsi", "esi", "si", "sil", ""}, {"rdi", "edi", "di", "dil", ""}, {"rbp", "ebp", "bp", "bpl", ""},
        {"rsp", "esp", "sp", "spl", ""}};
    for (unsigned r = 0; r < X86_REG_ENDING; r++) {
        const char *s = cs_reg_name(cs, r); int n; char tail[4] = "";
        reg_root[r] = -1;
        if (!s) continue;
        for (int i = 0; i < 8; i++) for (int j = 0; j < 5; j++) if (!strcmp(s, names[i][j])) reg_root[r] = i;
        if (sscanf(s, "r%d%3s", &n, tail) >= 1 && n >= 8 && n < 16 && (!*tail || (strchr("dwb", *tail) && !tail[1]))) reg_root[r] = n;
    }
}

/* ---- memory ---- */
static Cell *cell(u64 a, int create) {
    for (size_t h = mix(a);; h++) {
        Cell *c = &cells[h & (cell_cap - 1)];
        if (c->addr == a) return c;
        if (c->addr) continue;
        if (!create) return NULL;
        c->addr = a; c->set = calloc(1, sizeof *c->set);
        return c;
    }
}
static void forget(u64 a, u64 n) {
    for (u64 i = 0; i < n && i < 0x1000000; i++) {
        Cell *c = cell(a + i, 0);
        if (c) { clear(c->set); c->direct = 0; }
    }
}
static void load(u64 a, int n, Set *out) {
    clear(out);
    for (int i = 0; i < n; i++) { Cell *c = cell(a + i, 0); if (c) add(out, c->set); }
}
static void mark_read(u64 a, int n, int helper) {
    for (int i = 0; i < n; i++) {
        Cell *c = cell(a + i, 0);
        if (!c || !c->set->some) continue;
        c->read = 1;
        if (!helper) EACH(label, c->set) stat[label].reads++;
    }
}
static int is_direct(u64 a, int n) {   /* the bytes there are an unchanged copy of ROM bytes */
    int some = 0;
    for (int i = 0; i < n; i++) {
        Cell *c = cell(a + i, 0);
        if (!c || !c->direct) return 0;
        some |= c->set->some;
    }
    return some;
}
static void store(u64 a, int n, const Set *s, int direct) {
    for (int i = 0; i < n; i++) {
        Cell *c = cell(a + i, 1);
        copy(c->set, s); c->direct = direct; c->read = 0;
        EACH(label, s) stat[label].copies++;
    }
}
static int from_image(u64 a, int n, Set *out) {
    u64 off;
    clear(out);
    if (!in_image(a, &off)) return 0;
    for (u64 k = off; k < off + n && k < ROM_MAX; k++) {
        int l = label_of[k];
        if (l) { out->w[(l - 1) / 64] |= 1ULL << (l - 1) % 64; out->some = 1; }
    }
    return out->some;
}
/* The labels of a memory read; the return value says if it is an unchanged copy. */
static int read_labels(u64 a, int n, int helper, Set *out) {
    if (from_image(a, n, out)) return 1;
    load(a, n, out); mark_read(a, n, helper);
    return is_direct(a, n);
}

/* ---- what was found ---- */
static u64 end_key(const End *e) {
    u64 h = mix((u64)e->label ^ (u64)e->size << 20 ^ (u64)e->kind << 28 ^ (u64)(e->fn + 1) << 32 ^ e->pc ^ (u64)e->copied << 60);
    for (const char *p = e->dest; *p; p++) h = h * 31 + (unsigned char)*p;
    return mix(h);
}
static u64 use_key(const Use *u) { return mix((u64)u->label ^ (u64)(u->fn + 1) << 32 ^ u->pc ^ (u64)u->kind << 59); }
static void rebuild(void) {
    if (nend * 10 > end_cap * 6) {
        free(end_slot); end_cap *= 2; end_slot = calloc(end_cap, sizeof *end_slot);
        for (size_t i = 0; i < nend; i++) { u64 h = end_key(&ends[i]); while (end_slot[h & (end_cap - 1)]) h++; end_slot[h & (end_cap - 1)] = i + 1; }
    }
    if (nuse * 10 > use_cap * 6) {
        free(use_slot); use_cap *= 2; use_slot = calloc(use_cap, sizeof *use_slot);
        for (size_t i = 0; i < nuse; i++) { u64 h = use_key(&uses[i]); while (use_slot[h & (use_cap - 1)]) h++; use_slot[h & (use_cap - 1)] = i + 1; }
    }
}
static void end(const Set *s, int size, int kind, int fn, const cs_insn *x, const char *dest, u64 value, int copied) {
    int mixed = count(s);
    End n = {.kind = kind, .fn = fn, .size = size, .copied = copied, .pc = x->address};
    snprintf(n.dest, sizeof n.dest, "%s", dest);
    EACH(label, s) {
        n.label = label;
        u64 h = end_key(&n); End *e = NULL;
        for (uint32_t i; (i = end_slot[h & (end_cap - 1)]); h++, e = NULL) {
            e = &ends[i - 1];
            if (e->label == label && e->size == size && e->kind == kind && e->fn == fn && e->pc == n.pc && e->copied == copied && !strcmp(e->dest, n.dest)) break;
        }
        if (!e) {
            ends = grow(ends, nend, &end_room, sizeof *ends); e = &ends[nend++]; *e = n; end_slot[h & (end_cap - 1)] = nend;
            snprintf(e->op, sizeof e->op, "%s", x->mnemonic); e->lo = UINT64_MAX; e->mixed = mixed;
        }
        if (mixed < e->mixed) e->mixed = mixed;
        if (value < e->lo) e->lo = value;
        if (value > e->hi) e->hi = value;
        e->count++; e->value = value;
    }
    rebuild();
}
static void use(const Set *s, int kind, int fn, const cs_insn *x) {
    EACH(label, s) {
        Use n = {.label = label, .kind = kind, .fn = fn, .pc = x->address}, *u = NULL; u64 h = use_key(&n);
        for (uint32_t i; (i = use_slot[h & (use_cap - 1)]); h++, u = NULL) {
            u = &uses[i - 1];
            if (u->label == label && u->fn == fn && u->kind == kind && u->pc == n.pc) break;
        }
        if (!u) {
            uses = grow(uses, nuse, &use_room, sizeof *uses); u = &uses[nuse++]; *u = n; use_slot[h & (use_cap - 1)] = nuse;
            snprintf(u->op, sizeof u->op, "%s", x->mnemonic);
        }
        u->count++;
    }
    rebuild();
}

/* ---- pointers: an argument that holds a ROM offset or an address in the image, and a read exactly there before the call returns ---- */
static void open_pointers(u64 ret) {
    static const int arg[] = {RDI, RSI, RDX, RCX, R8, R9};
    Pointer *p = &pointer[npointer < 255 ? npointer : 255]; p->n = 0; p->ret = ret; p->opened = nblock;
    for (int i = 0; i < 6; i++) {
        const Set *s = &reg_set[arg[i]]; u64 v = reg[arg[i]], off = v;
        if (!s->some || count(s) > POINTER_MIX || !((v >= 0x100 && v < rom_len) || in_image(v, &off))) continue;
        p->arg[p->n].off = off; p->arg[p->n++].set = *s;
    }
    if (p->n && npointer < 255) npointer++;
}
static void follow_pointers(u64 pc) {
    int keep = 0;
    for (int i = 0; i < npointer; i++) if (pointer[i].ret != pc && nblock - pointer[i].opened <= POINTER_BLOCKS) {
        if (keep != i) pointer[keep] = pointer[i];
        keep++;
    }
    npointer = keep;
    for (int i = 0; npointer && i < nevent; i++) {
        u64 off;
        if (event[i].kind != 'R' || !in_image(event[i].a, &off)) continue;
        for (int j = 0; j < npointer; j++) for (int k = 0; k < pointer[j].n; k++) if (pointer[j].arg[k].off == off)
            EACH(label, &pointer[j].arg[k].set) for (int q = 0; q < 16; q++) {
                if (!leads[label][q]) leads[label][q] = off;
                if (leads[label][q] == off) break;
            }
    }
}

/* ---- decode ---- */
static unsigned sort_of(const char *m) {
    static const struct { const char *name; unsigned is; } one[] = {
        {"cmp", COMPARE}, {"test", COMPARE}, {"add", ARITH}, {"sub", ARITH}, {"and", ARITH}, {"or", ARITH}, {"xor", ARITH}, {"imul", ARITH},
        {"inc", ARITH}, {"dec", ARITH}, {"neg", ARITH}, {"not", ARITH}, {"shl", ARITH}, {"shr", ARITH}, {"sar", ARITH}, {"sal", ARITH},
        {"rol", ARITH}, {"ror", ARITH}, {"mov", MOVE | PLAIN}, {"movzx", MOVE | PLAIN}, {"movsx", MOVE | PLAIN}, {"movsxd", MOVE | PLAIN},
        {"pop", MOVE | PLAIN | POP}, {"lea", MOVE | LEA}, {"push", PUSH}, {"bt", BIT}, {"bts", BIT}, {"btr", BIT}, {"btc", BIT},
        {"mul", WIDE}, {"div", WIDE}, {"idiv", WIDE}, {"call", CALL}};
    static const char *vector[] = {"movd", "movq", "movss", "movsd", "movups", "movaps"};
    unsigned is = 0;
    for (size_t i = 0; i < sizeof one / sizeof *one; i++) if (!strcmp(m, one[i].name)) is |= one[i].is;
    for (size_t i = 0; i < sizeof vector / sizeof *vector; i++) if (!strncmp(m, vector[i], strlen(vector[i]))) is |= MOVE;
    if (!strncmp(m, "set", 3)) is |= SETCC;
    if (!strncmp(m, "cmov", 4)) is |= CMOV;
    if (!strncmp(m, "ret", 3)) is |= RET;
    if (!strncmp(m, "rep", 3)) is |= REP;
    if (strstr(m, "movs") && !strstr(m, "movsx")) is |= MOVS;
    if (strstr(m, "stos")) is |= STOS;
    if (strstr(m, "lods")) is |= LODS;
    if (*m == 'j') is |= strcmp(m, "jmp") ? JUMP | JCC : JUMP;
    return is;
}
static Code *decode(u64 pc) {
    size_t h = mix(pc);
    while (decoded[h & (code_cap - 1)].pc && decoded[h & (code_cap - 1)].pc != pc) h++;
    Code *c = &decoded[h & (code_cap - 1)];
    if (c->pc) return c;
    const uint8_t *p = code + (pc - code_base); size_t left = code_len - (pc - code_base); u64 at = pc;
    cs_insn *in = cs_malloc(cs);
    for (c->pc = pc; c->n < 256 && left && cs_disasm_iter(cs, &p, &left, &at, in);) {
        c->v = realloc(c->v, (c->n + 1) * sizeof *c->v);
        Insn *i = &c->v[c->n++]; i->in = *in; i->detail = *in->detail; i->is = sort_of(in->mnemonic);
        if (i->is & (JUMP | CALL | RET) || !strcmp(in->mnemonic, "syscall") || !strcmp(in->mnemonic, "ud2") || !strcmp(in->mnemonic, "int3")) break;
    }
    cs_free(in, 1);
    return c;
}
static u64 compute(u64 a, u64 b, const char *m) {
    switch (m[0] << 8 | m[1]) {
    case 'a' << 8 | 'd': return a + b;
    case 's' << 8 | 'u': return a - b;
    case 'a' << 8 | 'n': return a & b;
    case 'o' << 8 | 'r': return a | b;
    case 'x' << 8 | 'o': return a ^ b;
    case 'i' << 8 | 'm': return a * b;
    case 'i' << 8 | 'n': return a + 1;
    case 'd' << 8 | 'e': return a - 1;
    case 's' << 8 | 'h': return m[2] == 'l' ? a << (b & 63) : a >> (b & 63);
    case 's' << 8 | 'a': return m[2] == 'l' ? a << (b & 63) : a >> (b & 63);
    case 'n' << 8 | 'e': return -a;
    case 'n' << 8 | 'o': return ~a;
    }
    return a;
}

/* ---- run ---- */
static u64 address(const cs_x86_op *o) {
    int b = root(o->mem.base), i = root(o->mem.index);
    return o->mem.disp + (b >= 0 ? reg[b] : 0) + (i >= 0 ? reg[i] * o->mem.scale : 0);
}
static int take(int kind, u64 a, int size) {   /* the recorded access of this operand */
    for (int near = 0; near < 2; near++) for (int i = 0; i < nevent; i++) {
        Event *e = &event[i];
        if (e->used || e->kind != kind || !(near ? e->a < a + (size ? size : 1) && e->a + e->n > a : e->a == a)) continue;
        e->used = 1;
        return i;
    }
    return -1;
}
static void stand_in(const Block *b, const Event *e) {   /* the recorder did a copy or a clear itself */
    u64 src = b->reg[RSI], n = e->len;
    if (b->pc >= code_base || e->a != b->reg[RDI] || n != b->reg[RDX] || src < 0x100000 || n > 0x10000) { forget(e->a, n); return; }
    Set *s = calloc(n, sizeof *s); int *direct = calloc(n, sizeof *direct);
    for (u64 i = 0; i < n; i++) direct[i] = read_labels(src + i, 1, 1, &s[i]);
    forget(e->a, n);
    for (u64 i = 0; i < n; i++) if (s[i].some) store(e->a + i, 1, &s[i], direct[i]);
    free(s); free(direct);
}
static void outside(const Block *b, int only_unused) {   /* writes that no followed instruction explains */
    for (int i = 0; i < nevent; i++) {
        if (event[i].kind == 'W' && !(only_unused && event[i].used)) forget(event[i].a, event[i].n);
        else if (event[i].kind == 'P') stand_in(b, &event[i]);
    }
}
static int matters(void) {
    static Set s;
    for (int r = 0; r < 16; r++) if (reg_set[r].some) return 1;
    for (int i = 0; i < nevent; i++) if (event[i].kind == 'R') {
        if (from_image(event[i].a, event[i].n, &s)) return 1;
        load(event[i].a, event[i].n, &s);
        if (s.some) return 1;
    }
    return 0;
}
static void string_op(const Insn *i, int fn, Set *seen, int *direct) {
    int width = i->detail.x86.op_count ? i->detail.x86.operands[0].size : 1; char dst[80];
    u64 n = i->is & REP && reg[RCX] ? reg[RCX] : 1;
    if (width < 1) width = 1;
    for (u64 q = 0; q < n && q < 4096; q++) {
        static Set one; clear(&one);
        if (i->is & (MOVS | LODS)) {
            int e = take('R', reg[RSI], width);
            if (e >= 0) {
                *direct = read_labels(event[e].a, event[e].n, is_helper(fn), &one); add(seen, &one);
                if (i->is & LODS) { reg[RAX] = event[e].v; copy(&reg_set[RAX], &one); reg_direct[RAX] = *direct; }
            }
            reg[RSI] += width;
        }
        if (i->is & (MOVS | STOS)) {
            int e = take('W', reg[RDI], width);
            if (e >= 0) {
                const Set *s = i->is & MOVS ? &one : &reg_set[RAX]; Area *o = object_at(event[e].a);
                store(event[e].a, event[e].n, s, i->is & MOVS ? *direct : reg_direct[RAX]);
                if (s->some && o) { snprintf(dst, sizeof dst, "%s+0x%" PRIx64, o->name, event[e].a - o->a); end(s, event[e].n, E_STORE, fn, &i->in, dst, event[e].v, 1); }
            }
            reg[RDI] += width;
        }
    }
    if (i->is & REP) reg[RCX] = 0;
}
static void call(const Insn *i, int fn, int memread) {
    static const int arg[] = {RDI, RSI, RDX, RCX, R8, R9}; static const char *names[] = {"rdi", "rsi", "rdx", "rcx", "r8", "r9"};
    const cs_x86_op *o = i->detail.x86.operands; u64 to = 0; char dst[80];
    if (o->type == X86_OP_IMM) to = o->imm;
    else if (o->type == X86_OP_REG && root(o->reg) >= 0) to = reg[root(o->reg)];
    else if (o->type == X86_OP_MEM && memread >= 0) to = event[memread].v;
    int helper = in_code(to) && is_helper(func_at(to));
    for (int q = 0; q < 6; q++) if (reg_set[arg[q]].some) {
        use(&reg_set[arg[q]], helper ? U_MOVE : U_CALL, fn, &i->in);
        snprintf(dst, sizeof dst, "call=0x%" PRIx64 " arg=%s", to, names[q]);
        end(&reg_set[arg[q]], 8, E_ARGUMENT, fn, &i->in, dst, reg[arg[q]], 0);
    }
    open_pointers(i->in.address + i->in.size);
    if (in_code(to)) return;
    /* the kernel's register write: one argument is a register offset, r8 the value, each from its own bytes */
    static const int place[] = {RSI, RDX, RCX}; const Set *value = &reg_set[R8];
    for (int q = 0; q < 3; q++) {
        const Set *s = &reg_set[place[q]]; u64 a = reg[place[q]]; int shared = 0;
        if (!s->some || a < 0x100 || a >= 0x1000000 || a & 3 || !value->some || reg[R8] > UINT32_MAX) continue;
        for (int w = 0; w < SETWORDS; w++) shared |= (s->w[w] & value->w[w]) != 0;
        if (shared) continue;
        snprintf(dst, sizeof dst, "0x%" PRIx64, a);
        end(s, 4, E_REGISTER, fn, &i->in, dst, reg[R8], 0); end(value, 4, E_REGISTER, fn, &i->in, dst, reg[R8], 0);
    }
}
static void write_out(const Insn *i, int fn, const Event *e, const Set *s, int copied) {
    static Set all; Area *o = object_at(e->a); char dst[80]; int kind = -1;
    copy(&all, s);
    if (i->is & PUSH && i->detail.x86.operands[0].type == X86_OP_REG) {
        int r = root(i->detail.x86.operands[0].reg); copy(&all, &reg_set[r]); copied = reg_direct[r];
    }
    if (fn == control_fn) add(&all, &control_set);
    if (o) { kind = E_STORE; snprintf(dst, sizeof dst, "%s+0x%" PRIx64, o->name, e->a - o->a); }
    else if (e->a >= MMIO && e->a < MMIO + MMIO_SIZE) { kind = E_REGISTER; snprintf(dst, sizeof dst, "0x%" PRIx64, e->a - MMIO); }
    if (all.some && kind >= 0) {
        use(s, U_STORE, fn, &i->in); end(s, e->n, kind, fn, &i->in, dst, e->v, copied);
        if (fn == control_fn) end(&control_set, e->n, E_UNDER, fn, &i->in, dst, e->v, 0);
    }
    forget(e->a, e->n);
    if (all.some) store(e->a, e->n, &all, copied);
}
static void step(const Insn *i, int fn, u64 next) {
    static Set source, seen, addr, value; static u64 compared;
    const cs_insn *x = &i->in; const cs_x86 *d = &i->detail.x86; const char *m = x->mnemonic; unsigned is = i->is; char dst[80];
    const cs_x86_op *to = d->op_count ? &d->operands[0] : NULL, *from = d->op_count > 1 ? &d->operands[1] : NULL;
    int memread = -1, memwrite = -1, direct = 0, copied = 0;
    clear(&source); clear(&seen); clear(&addr); clear(&value);
    for (int j = 0; j < d->op_count; j++) {
        const cs_x86_op *o = &d->operands[j];
        if (o->type == X86_OP_REG && root(o->reg) >= 0) {
            int in_address = 0;
            for (int k = 0; k < d->op_count; k++) if (d->operands[k].type == X86_OP_MEM) in_address |= d->operands[k].mem.base == o->reg || d->operands[k].mem.index == o->reg;
            add(in_address ? &addr : &source, &reg_set[root(o->reg)]);
        } else if (o->type == X86_OP_MEM) {
            int b = root(o->mem.base), r = root(o->mem.index), access = o->access; u64 a = address(o);
            if (b >= 0 && b != RSP) add(&addr, &reg_set[b]);
            if (r >= 0) add(&addr, &reg_set[r]);
            if (!access) access = j == 0 && !(is & (COMPARE | PUSH | POP)) ? CS_AC_WRITE : CS_AC_READ;
            if (access & CS_AC_READ) memread = take('R', a, o->size);
            if (access & CS_AC_WRITE) memwrite = take('W', a, o->size);
        }
    }
    if (is & PUSH) memwrite = take('W', reg[RSP] - 8, 8);
    if (is & POP) memread = take('R', reg[RSP], 8);
    if (memread >= 0) {
        const Event *e = &event[memread]; u64 off;
        direct = read_labels(e->a, e->n, is_helper(fn), &seen);
        if (addr.some && in_image(e->a, &off)) { snprintf(dst, sizeof dst, "VBIOS+0x%" PRIx64, off); end(&addr, e->n, E_TABLE, fn, x, dst, off, 0); }
        else if (addr.some) { Area *o = object_at(e->a); end(&addr, e->n, E_CHOOSES, fn, x, o ? o->name : "memory", e->a, 0); }
    }
    if (is & (MOVS | STOS | LODS)) { clear(&seen); string_op(i, fn, &seen, &direct); }
    add(&source, &seen);

    int r = to && to->type == X86_OP_REG ? root(to->reg) : -1, s = from && from->type == X86_OP_REG ? root(from->reg) : -1;
    if (s >= 0) { copy(&value, &reg_set[s]); copied = reg_direct[s]; }
    else if (from && from->type == X86_OP_MEM) { copy(&value, &seen); copied = direct; }
    else if (!from) { copy(&value, &source); copied = value.some; }
    if (is & POP) copy(&value, &seen);
    use(&addr, U_ADDRESS, fn, x);
    if (is & COMPARE) use(&source, U_COMPARE, fn, x);
    else if (is & BIT) use(&source, U_BIT, fn, x);
    else if (is & CMOV) { use(&source, U_CMOV, fn, x); use(&flag_set, U_CMOV, fn, x); }
    else if (is & SETCC) use(&flag_set, U_SETCC, fn, x);
    else if (is & ARITH) use(&source, U_ARITHMETIC, fn, x);
    else if (is & MOVE) use(&value, U_MOVE, fn, x);
    if (is & BIT) add(&flag_set, &source);
    if (is & (SETCC | CMOV)) { add(&value, &flag_set); end(&value, to ? to->size : 1, E_CHOOSES, fn, x, is & CMOV ? "cmovcc" : "setcc", r >= 0 ? reg[r] : 0, 0); }
    if (r >= 0 && is & ARITH) add(&value, &reg_set[r]);
    if (is & LEA) {
        copy(&value, &addr);
        if (r >= 0) { copy(&reg_set[r], &value); reg_direct[r] = 0; }
        end(&value, to->size, E_CHOOSES, fn, x, cs_reg_name(cs, to->reg), r >= 0 ? reg[r] : 0, 0);
    }
    if (is & ARITH && (m[0] == 'x' || m[1] == 'u') && s >= 0 && to->type == X86_OP_REG && to->reg == from->reg) clear(&value);
    if (!strcmp(m, "and") && from && from->type == X86_OP_IMM && !from->imm) clear(&value);
    if (r >= 0 && is & CMOV) { add(&value, &reg_set[r]); add(&value, &flag_set); }
    if (r >= 0 && is & (PLAIN | CMOV | SETCC)) {
        if (to->size < 4) add(&value, &reg_set[r]);
        copy(&reg_set[r], is & POP ? &seen : &value); reg_direct[r] = is & POP ? direct : copied;
        if (s >= 0) reg[r] = reg[s];
        else if (from && from->type == X86_OP_IMM) reg[r] = from->imm;
        else if (from && from->type == X86_OP_MEM && memread >= 0) reg[r] = event[memread].v;
    } else if (r >= 0 && is & (ARITH | COMPARE)) {
        u64 b = !from ? 1 : s >= 0 ? reg[s] : from->type == X86_OP_IMM ? (u64)from->imm : from->type == X86_OP_MEM && memread >= 0 ? event[memread].v : 0;
        if (r != RSP) add(&reg_set[r], &value);
        reg_direct[r] = 0;
        if (is & ARITH) reg[r] = compute(reg[r], b, m);
        if (r != RSP && is & ARITH) end(&source, to->size, E_COMPUTE, fn, x, cs_reg_name(cs, to->reg), reg[r], 0);
    }
    if (!strcmp(m, "xchg") && r >= 0 && s >= 0) {
        static Set t; copy(&t, &reg_set[r]); copy(&reg_set[r], &reg_set[s]); copy(&reg_set[s], &t);
        u64 v = reg[r]; reg[r] = reg[s]; reg[s] = v; int k = reg_direct[r]; reg_direct[r] = reg_direct[s]; reg_direct[s] = k;
    }
    if (is & WIDE) { add(&reg_set[RAX], &value); add(&reg_set[HIGH], &value); reg_direct[RAX] = reg_direct[HIGH] = 0; }
    if (memwrite >= 0) write_out(i, fn, &event[memwrite], &value, copied);
    if (is & (COMPARE | ARITH)) {
        copy(&flag_set, &source); compared = 0;
        for (int q = 0; is & COMPARE && q < d->op_count; q++) if (d->operands[q].type == X86_OP_IMM) compared = d->operands[q].imm;
    }
    if (is & JCC && flag_set.some) {
        use(&flag_set, U_BRANCH, fn, x); snprintf(dst, sizeof dst, "0x%" PRIx64, (u64)d->operands[0].imm); end(&flag_set, 1, E_BRANCH, fn, x, dst, compared, 0);
        copy(&control_set, &flag_set); control_fn = fn; control_age = 0;
    }
    if (is & CALL) call(i, fn, memread);
    if (is & RET) end(&reg_set[RAX], 8, E_RETURN, fn, x, "rax", reg[RAX], 0);
    if (fn == control_fn && is & JUMP && !(is & JCC) && next == (u64)d->operands[0].imm) control_fn = -1;
    if (fn == control_fn && ++control_age > CONTROL_REACH) control_fn = -1;
    if (is & PUSH) reg[RSP] -= 8;
    if (is & POP) reg[RSP] += 8;
    clear(&reg_set[RSP]);
}
static void run(const Block *b, u64 next) {
    int fn = func_at(b->pc);
    nblock++;
    if (fn >= 0) ran[fn] = 1;
    if (b->pc) follow_pointers(b->pc);
    if (!b->pc || !matters() || !in_code(b->pc)) { outside(b, 0); return; }
    memcpy(reg, b->reg, sizeof reg);
    Code *c = decode(b->pc);
    for (int i = 0; i < c->n; i++) {
        const cs_insn *x = &c->v[i].in;
        step(&c->v[i], fn, next);
        if ((x->address + x->size >= next && next > x->address) || c->v[i].is & (JUMP | CALL | RET)) break;
    }
    outside(b, 1);
    clear(&reg_set[RSP]);
}

/* ---- files ---- */
static unsigned char *whole(const char *path, size_t *len) {
    FILE *f = fopen(path, "rb"); unsigned char *p;
    if (!f) die("cannot open", path);
    fseek(f, 0, SEEK_END); *len = ftell(f); rewind(f); p = malloc(*len + 1);
    if (fread(p, 1, *len, f) != *len) die("cannot read", path);
    fclose(f);
    return p;
}
static u64 word(const unsigned char *p) { u64 v; memcpy(&v, p, 8); return v; }
static void part(const char *path, void (*block)(const Block *, u64)) {   /* a block runs when the next one starts: that gives its events and its end */
    static Block now; static int have; size_t len; uLongf n = 256 << 20;
    if (!path) { if (have) block(&now, 0); return; }
    unsigned char *z = whole(path, &len), *d = malloc(n);
    if (uncompress(d, &n, z, len) != Z_OK) die("cannot unpack", path);
    for (size_t i = 0; i < n;) {
        int kind = d[i++];
        if (kind == 'B') {
            u64 pc = word(d + i);
            if (have) block(&now, pc);
            now.pc = pc; memcpy(now.reg, d + i + 8, sizeof now.reg); i += 140; have = 1; nevent = 0;
            continue;
        }
        if (nevent == MAX_EVENTS) die("too many accesses in a block:", path);
        Event *e = &event[nevent++]; *e = (Event){.kind = kind, .a = word(d + i)};
        if (kind == 'P') { memcpy(&e->len, d + i + 8, 4); i += 12 + e->len; }
        else if (kind == 'R' || kind == 'W') { e->n = d[i + 8] & 127; e->v = word(d + i + 9); i += 17; }
        else die("unknown row in", path);
    }
    free(z); free(d);
}
static int by_path(const void *a, const void *b) { return strcmp(*(char *const *)a, *(char *const *)b); }
static void recording(const char *folder, void (*block)(const Block *, u64)) {
    char *path[1000]; int n = 0; DIR *d = opendir(folder);
    if (!d) die("cannot open", folder);
    for (struct dirent *e; (e = readdir(d));) if (!strncmp(e->d_name, "part-", 5) && n < 1000 && asprintf(&path[n], "%s/%s", folder, e->d_name) > 0) n++;
    closedir(d); qsort(path, n, sizeof *path, by_path);
    for (int i = 0; i < n; i++) part(path[i], block);
    part(NULL, block);
}
static void scan_block(const Block *b, u64 next) {
    (void)b; (void)next;
    for (int i = 0; i < nevent; i++) {
        u64 off;
        if (event[i].kind == 'R' && in_image(event[i].a, &off)) for (u64 k = off; k < off + event[i].n && k < ROM_MAX; k++) label_of[k] = 1;
    }
}
static int by_address(const void *a, const void *b) { u64 x = ((const Func *)a)->a, y = ((const Func *)b)->a; return (x > y) - (x < y); }
/* CONFIG: C base; I start end; A start end name (objects first, then allocations); F address helper name; L offset */
static void configure(const char *path) {
    FILE *f = fopen(path, "r"); char line[256], name[64]; unsigned long long a, b;
    if (!f) die("cannot open", path);
    while (fgets(line, sizeof line, f)) {
        if (sscanf(line, "C %llx", &a) == 1) code_base = a;
        else if (sscanf(line, "I %llx %llx", &a, &b) == 2 && nimage < 8) image[nimage++] = (Area){.a = a, .b = b};
        else if (sscanf(line, "A %llx %llx %63s", &a, &b, name) == 3 && nobject < 10000) { object[nobject] = (Area){.a = a, .b = b}; strcpy(object[nobject++].name, name); }
        else if (sscanf(line, "F %llx %llx %63s", &a, &b, name) == 3 && nfunc < 100000) { func[nfunc] = (Func){.a = a, .helper = b}; strcpy(func[nfunc++].name, name); }
        else if (sscanf(line, "L %llx", &a) == 1 && a < ROM_MAX) { ++nlabel; if (a < CUT) label_of[a] = nlabel; offset_of[nlabel] = a; }
    }
    fclose(f); qsort(func, nfunc, sizeof *func, by_address);
}
static FILE *out(const char *base, const char *name) {
    char *path; FILE *f = asprintf(&path, "%s.%s", base, name) > 0 ? fopen(path, "w") : NULL;
    if (!f) die("cannot write", name);
    free(path);
    return f;
}
static void results(const char *base) {
    for (size_t i = 0; i < cell_cap; i++) if (cells[i].addr && !cells[i].read && object_at(cells[i].addr)) EACH(label, cells[i].set) stat[label].unread++;
    FILE *f = out(base, "ends");
    for (End *e = ends; e < ends + nend; e++)
        fprintf(f, "%d\t%d\t%s\t%s\t%" PRIu64 "\t%s\t%s\t%" PRIu64 "\t0x%" PRIx64 "\t0x%" PRIx64 "\t%d\t%d\n", offset_of[e->label], e->size, end_names[e->kind],
                func_name(e->fn), e->pc, e->op, e->dest, e->count, e->lo, e->hi, e->copied, e->mixed);
    fclose(f); f = out(base, "uses");
    for (Use *u = uses; u < uses + nuse; u++)
        fprintf(f, "%d\t%" PRIu64 "\t%s\t%s\t%s\t%" PRIu64 "\n", offset_of[u->label], u->pc, func_name(u->fn), u->op, use_names[u->kind], u->count);
    fclose(f); f = out(base, "bytes");
    for (int i = 1; i <= nlabel; i++) fprintf(f, "%d\t%" PRIu64 "\t%" PRIu64 "\t%" PRIu64 "\n", offset_of[i], stat[i].copies, stat[i].reads, stat[i].unread);
    fclose(f); f = out(base, "leads");
    for (int i = 1; i <= nlabel; i++) for (int q = 0; q < 16 && leads[i][q]; q++) fprintf(f, "%d\t%" PRIu64 "\n", offset_of[i], leads[i][q]);
    fclose(f); f = out(base, "ran");
    for (int i = 0; i < nfunc; i++) if (ran[i]) fprintf(f, "%s\n", func[i].name);
    fclose(f);
}
int main(int argc, char **argv) {
    int full = argc == 7 && !strcmp(argv[1], "run");
    if (!full && !(argc == 5 && !strcmp(argv[1], "scan"))) die("usage: follow scan RECORDING ROM CONFIG | run RECORDING ROM CODE CONFIG OUT", "");
    size_t len; free(whole(argv[3], &rom_len));
    configure(argv[full ? 5 : 4]);
    if (!full) {
        recording(argv[2], scan_block);
        for (int i = 0; i < ROM_MAX; i++) if (label_of[i]) printf("%d\n", i);
        return 0;
    }
    if (nlabel > SETWORDS * 64) die("SETWORDS is too small", "");
    code = whole(argv[4], &len); code_len = len;
    cells = calloc(cell_cap, sizeof *cells); object_memo = calloc(cell_cap, sizeof *object_memo); decoded = calloc(code_cap, sizeof *decoded);
    ran = calloc(nfunc, 1); end_slot = calloc(end_cap, sizeof *end_slot); use_slot = calloc(use_cap, sizeof *use_slot);
    if (cs_open(CS_ARCH_X86, CS_MODE_64, &cs)) die("capstone", "");
    cs_option(cs, CS_OPT_DETAIL, CS_OPT_ON); name_registers();
    recording(argv[2], run); results(argv[6]);
    return 0;
}
