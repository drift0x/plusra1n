/* Panic text screen for the iPadOS 17.7.11 kernel on the 6s Plus (kernel_fbmark 'io_panic', kernel_panic_text).
 *
 * Called from the io_panic dispatcher at panic_trap_to_debugger's first instruction with the panic's own arguments
 * (x0 = format, x1 = va_list *, x2 = reason, x6 = panic caller) and interrupts masked. If the video console is up
 * (vinfo.v_baseaddr != 0 and the geometry is sane) it clears the screen, prints a header and the fully formatted
 * panic message with its own 5x8 font, and holds in `b .` forever. Otherwise it returns 0 and the dispatcher falls
 * through to the stripe-code hold.
 *
 * Self-contained: no kernel calls, no allocation, no locks, no writable globals. Every loop is bounded. Pointers are
 * read only if they are kernel addresses (top 16 bits all ones); a fault inside this code panics again, re-enters the
 * dispatcher, and is recognised (exception panic whose pc lies in this blob) so the stripes show it instead.
 *
 * Built with kernel_compile.c_helper (flags there); PT_HOST_TEST builds the same file as a host library for tests.
 */
typedef unsigned char u8;
typedef unsigned int u32;
typedef int s32;
typedef unsigned long long u64;
typedef long long s64;
typedef unsigned long uptr;

/* osfmk/console/video_console.c `struct vc_info`; layout verified in initialize_screen (docs/research/ios17). */
struct vc_info {
    u32 v_height, v_width, v_depth, v_rowbytes;
    uptr v_baseaddr;
    u32 v_type;
    char v_name[32];
    u64 v_physaddr;
    u32 v_rows, v_columns, v_rowscanbytes, v_scale, v_rotate, v_reserved[3];
};
_Static_assert(__builtin_offsetof(struct vc_info, v_baseaddr) == 0x10, "vinfo base layout");
_Static_assert(__builtin_offsetof(struct vc_info, v_physaddr) == 0x40, "vinfo physaddr layout");
_Static_assert(__builtin_offsetof(struct vc_info, v_rows) == 0x48, "vinfo rows layout");

/* Filled in at placement (kernel_panic_text.place): link VAs, so slide = runtime address - self. */
struct pt_config {
    u64 self;               /* link VA of this record */
    u64 vinfo;              /* link VA of vinfo */
    u64 exception_format;   /* link VA of "%s at pc 0x%016llx, lr 0x%016llx ..." */
    u64 start, size;        /* link VA and size of this blob (re-entry check) */
};

#define PT_FMT_MAX 2048u      /* characters read from a format string */
#define PT_STR_MAX 1024u      /* characters read from one %s argument without a precision */
#define PT_OUT_MAX 8192u      /* characters emitted per formatter call */
#define PT_ARGS_MAX 64u       /* varargs slots consumed (the exception panic format takes 41) */
#define PT_FIRST 0x20
#define PT_LAST 0x7e
#define PT_CELL_W 6
#define PT_CELL_H 10
#define PT_WHITE 0xffffffffu
#define PT_BLACK 0x00000000u

#ifdef PT_HOST_TEST
#define PT_READABLE(p) ((uptr)(p) >= 0x1000 && ((uptr)(p) >> 48) == 0)
#define PT_EXPORT __attribute__((visibility("default")))
#else
#define PT_READABLE(p) (((uptr)(p) >> 48) == 0xffff)
#define PT_EXPORT
#endif

/* 5x8 ASCII font, 0x20..0x7e: five columns per glyph, bit 0 = top row, bit 7 = descender row. */
static const u8 pt_font[95][5] = {
 {0x00,0x00,0x00,0x00,0x00},{0x00,0x00,0x5f,0x00,0x00},{0x00,0x07,0x00,0x07,0x00},{0x14,0x7f,0x14,0x7f,0x14},
 {0x24,0x2a,0x7f,0x2a,0x12},{0x23,0x13,0x08,0x64,0x62},{0x36,0x49,0x56,0x20,0x50},{0x00,0x08,0x07,0x03,0x00},
 {0x00,0x1c,0x22,0x41,0x00},{0x00,0x41,0x22,0x1c,0x00},{0x2a,0x1c,0x7f,0x1c,0x2a},{0x08,0x08,0x3e,0x08,0x08},
 {0x00,0x80,0x70,0x30,0x00},{0x08,0x08,0x08,0x08,0x08},{0x00,0x00,0x60,0x60,0x00},{0x20,0x10,0x08,0x04,0x02},
 {0x3e,0x51,0x49,0x45,0x3e},{0x00,0x42,0x7f,0x40,0x00},{0x72,0x49,0x49,0x49,0x46},{0x21,0x41,0x49,0x4d,0x33},
 {0x18,0x14,0x12,0x7f,0x10},{0x27,0x45,0x45,0x45,0x39},{0x3c,0x4a,0x49,0x49,0x31},{0x41,0x21,0x11,0x09,0x07},
 {0x36,0x49,0x49,0x49,0x36},{0x46,0x49,0x49,0x29,0x1e},{0x00,0x00,0x14,0x00,0x00},{0x00,0x40,0x34,0x00,0x00},
 {0x00,0x08,0x14,0x22,0x41},{0x14,0x14,0x14,0x14,0x14},{0x00,0x41,0x22,0x14,0x08},{0x02,0x01,0x59,0x09,0x06},
 {0x3e,0x41,0x5d,0x59,0x4e},{0x7c,0x12,0x11,0x12,0x7c},{0x7f,0x49,0x49,0x49,0x36},{0x3e,0x41,0x41,0x41,0x22},
 {0x7f,0x41,0x41,0x41,0x3e},{0x7f,0x49,0x49,0x49,0x41},{0x7f,0x09,0x09,0x09,0x01},{0x3e,0x41,0x41,0x51,0x73},
 {0x7f,0x08,0x08,0x08,0x7f},{0x00,0x41,0x7f,0x41,0x00},{0x20,0x40,0x41,0x3f,0x01},{0x7f,0x08,0x14,0x22,0x41},
 {0x7f,0x40,0x40,0x40,0x40},{0x7f,0x02,0x1c,0x02,0x7f},{0x7f,0x04,0x08,0x10,0x7f},{0x3e,0x41,0x41,0x41,0x3e},
 {0x7f,0x09,0x09,0x09,0x06},{0x3e,0x41,0x51,0x21,0x5e},{0x7f,0x09,0x19,0x29,0x46},{0x26,0x49,0x49,0x49,0x32},
 {0x03,0x01,0x7f,0x01,0x03},{0x3f,0x40,0x40,0x40,0x3f},{0x1f,0x20,0x40,0x20,0x1f},{0x3f,0x40,0x38,0x40,0x3f},
 {0x63,0x14,0x08,0x14,0x63},{0x03,0x04,0x78,0x04,0x03},{0x61,0x59,0x49,0x4d,0x43},{0x00,0x7f,0x41,0x41,0x41},
 {0x02,0x04,0x08,0x10,0x20},{0x00,0x41,0x41,0x41,0x7f},{0x04,0x02,0x01,0x02,0x04},{0x40,0x40,0x40,0x40,0x40},
 {0x00,0x03,0x07,0x08,0x00},{0x20,0x54,0x54,0x78,0x40},{0x7f,0x28,0x44,0x44,0x38},{0x38,0x44,0x44,0x44,0x28},
 {0x38,0x44,0x44,0x28,0x7f},{0x38,0x54,0x54,0x54,0x18},{0x00,0x08,0x7e,0x09,0x02},{0x18,0xa4,0xa4,0x9c,0x78},
 {0x7f,0x08,0x04,0x04,0x78},{0x00,0x44,0x7d,0x40,0x00},{0x20,0x40,0x40,0x3d,0x00},{0x7f,0x10,0x28,0x44,0x00},
 {0x00,0x41,0x7f,0x40,0x00},{0x7c,0x04,0x78,0x04,0x78},{0x7c,0x08,0x04,0x04,0x78},{0x38,0x44,0x44,0x44,0x38},
 {0xfc,0x18,0x24,0x24,0x18},{0x18,0x24,0x24,0x18,0xfc},{0x7c,0x08,0x04,0x04,0x08},{0x48,0x54,0x54,0x54,0x24},
 {0x04,0x04,0x3f,0x44,0x24},{0x3c,0x40,0x40,0x20,0x7c},{0x1c,0x20,0x40,0x20,0x1c},{0x3c,0x40,0x30,0x40,0x3c},
 {0x44,0x28,0x10,0x28,0x44},{0x4c,0x90,0x90,0x90,0x7c},{0x44,0x64,0x54,0x4c,0x44},{0x00,0x08,0x36,0x41,0x00},
 {0x00,0x00,0x77,0x00,0x00},{0x00,0x41,0x36,0x08,0x00},{0x02,0x01,0x02,0x04,0x02},
};
_Static_assert(sizeof(pt_font) == 95 * 5, "Font must cover 0x20..0x7e");

struct pt_view {
    volatile u32 *base;
    u32 width, height, pitch;   /* pitch in pixels */
};

struct pt_canvas {
    struct pt_view view;
    u32 scale, x0, y0, cols, rows, col, row;
};

struct pt_sink {
    struct pt_canvas *canvas;   /* draw here, or */
    char *buf;                  /* collect here (host tests) */
    u32 len, cap, budget;
};

#ifdef PT_HOST_TEST
static struct pt_config pt_host_config;
static const struct pt_config *pt_config(void) { return &pt_host_config; }
#else
extern const struct pt_config *pt_config(void);
extern void pt_hold(void) __attribute__((noreturn));
#endif

static void pt_glyph(struct pt_canvas *c, int ch) {
    if (ch < PT_FIRST || ch > PT_LAST) ch = '?';
    const u8 *g = pt_font[ch - PT_FIRST];
    u32 s = c->scale;
    u32 px = c->x0 + c->col * PT_CELL_W * s, py = c->y0 + c->row * PT_CELL_H * s;
    for (u32 x = 0; x < 5; ++x) {
        u32 bits = g[x];
        for (u32 y = 0; y < 8; ++y) {
            if (!(bits & (1u << y))) continue;
            for (u32 dy = 0; dy < s; ++dy) {
                volatile u32 *line = c->view.base + (uptr)(py + y * s + dy) * c->view.pitch + px + x * s;
                for (u32 dx = 0; dx < s; ++dx) line[dx] = PT_WHITE;
            }
        }
    }
}

static void pt_put(struct pt_canvas *c, int ch) {
    if (ch == '\r') return;
    if (ch == '\n') { c->col = 0; ++c->row; return; }
    if (ch == '\t') ch = ' ';
    if (c->col >= c->cols) { c->col = 0; ++c->row; }
    if (c->row >= c->rows) return;
    if (ch != ' ') pt_glyph(c, ch);
    ++c->col;
}

static void pt_emit(struct pt_sink *s, int ch) {
    if (!s->budget) return;
    --s->budget;
    if (s->buf && s->len + 1 < s->cap) { s->buf[s->len++] = (char)ch; s->buf[s->len] = 0; }
    if (s->canvas) pt_put(s->canvas, ch);
}

static void pt_pad(struct pt_sink *s, int ch, s32 n) {
    for (s32 i = 0; i < n && i < 256; ++i) pt_emit(s, ch);
}

#define F_LEFT 1
#define F_PLUS 2
#define F_SPACE 4
#define F_ALT 8
#define F_ZERO 16

static void pt_number(struct pt_sink *s, u64 v, int negative, u32 base, int upper, s32 width, s32 prec, u32 flags,
                      const char *prefix) {
    char digits[24];
    u32 n = 0;
    const char *set = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    do { digits[n++] = set[v % base]; v /= base; } while (v && n < sizeof(digits));
    if (prec > 32) prec = 32;
    s32 zeros = prec > (s32)n ? prec - (s32)n : 0;
    char sign = negative ? '-' : (flags & F_PLUS) ? '+' : (flags & F_SPACE) ? ' ' : 0;
    s32 plen = 0;
    while (prefix && prefix[plen]) ++plen;
    s32 body = (s32)n + zeros + (sign ? 1 : 0) + plen;
    if ((flags & F_ZERO) && !(flags & F_LEFT) && prec < 0 && width > body) { zeros += width - body; body = width; }
    if (!(flags & F_LEFT)) pt_pad(s, ' ', width - body);
    if (sign) pt_emit(s, sign);
    for (s32 i = 0; i < plen; ++i) pt_emit(s, prefix[i]);
    pt_pad(s, '0', zeros);
    while (n) pt_emit(s, digits[--n]);
    if (flags & F_LEFT) pt_pad(s, ' ', width - body);
}

static void pt_string(struct pt_sink *s, const char *str, s32 width, s32 prec, u32 flags) {
    const char *text = str;
    u32 cap = PT_STR_MAX;
    if (!str) text = "(null)";
    else if (!PT_READABLE(str)) text = "(bad pointer)";
    if (prec >= 0 && (u32)prec < cap) cap = (u32)prec;
    u32 n = 0;
    while (n < cap && text[n]) ++n;
    if (!(flags & F_LEFT)) pt_pad(s, ' ', width - (s32)n);
    for (u32 i = 0; i < n; ++i) pt_emit(s, (u8)text[i]);
    if (flags & F_LEFT) pt_pad(s, ' ', width - (s32)n);
}

/* A subset of XNU's __doprnt: %% %c %s %d %i %u %o %x %X %p, flags -+ #0, width/precision (digits or *),
 * length h hh l ll q z j t L. Args are 8-byte slots (Darwin arm64 va_list). Missing args print '?'. */
static void pt_format(struct pt_sink *s, const char *fmt, const u64 *slots, u32 nslots) {
    u32 used = 0;
    if (!fmt) { pt_string(s, "(no format)", 0, -1, 0); return; }
    if (!PT_READABLE(fmt)) { pt_string(s, "(bad format pointer)", 0, -1, 0); return; }
    if (nslots > PT_ARGS_MAX) nslots = PT_ARGS_MAX;
    if (!slots) nslots = 0;
    for (u32 i = 0; i < PT_FMT_MAX && fmt[i]; ++i) {
        char ch = fmt[i];
        if (ch != '%') { pt_emit(s, (u8)ch); continue; }
        u32 start = i, flags = 0;
        s32 width = 0, prec = -1;
        int missing = 0;
#define NEXT_ARG() (used < nslots ? slots[used++] : (missing = 1, 0ULL))
        for (++i; i < PT_FMT_MAX; ++i) {
            char f = fmt[i];
            if (f == '-') flags |= F_LEFT;
            else if (f == '+') flags |= F_PLUS;
            else if (f == ' ') flags |= F_SPACE;
            else if (f == '#') flags |= F_ALT;
            else if (f == '0') flags |= F_ZERO;
            else break;
        }
        if (i < PT_FMT_MAX && fmt[i] == '*') {
            s64 w = (s64)(s32)NEXT_ARG();
            if (w < 0) { flags |= F_LEFT; w = -w; }
            width = (s32)(w > 256 ? 256 : w);
            ++i;
        } else {
            while (i < PT_FMT_MAX && fmt[i] >= '0' && fmt[i] <= '9') {
                if (width < 1000) width = width * 10 + (fmt[i] - '0');
                ++i;
            }
        }
        if (i < PT_FMT_MAX && fmt[i] == '.') {
            ++i;
            prec = 0;
            if (i < PT_FMT_MAX && fmt[i] == '*') {
                s64 p = (s64)(s32)NEXT_ARG();
                prec = p < 0 ? -1 : (s32)(p > 4096 ? 4096 : p);
                ++i;
            } else {
                while (i < PT_FMT_MAX && fmt[i] >= '0' && fmt[i] <= '9') {
                    if (prec < 100000) prec = prec * 10 + (fmt[i] - '0');
                    ++i;
                }
            }
        }
        if (width > 256) width = 256;
        u32 size = 32;   /* argument width in bits */
        for (u32 k = 0; k < 2 && i < PT_FMT_MAX; ++k) {
            char l = fmt[i];
            if (l == 'h') { size = size == 16 ? 8 : 16; ++i; }
            else if (l == 'l' || l == 'q' || l == 'z' || l == 'j' || l == 't' || l == 'L') { size = 64; ++i; }
            else break;
        }
        if (i >= PT_FMT_MAX || !fmt[i]) {             /* truncated conversion: print it literally */
            for (u32 j = start; j < i && j < PT_FMT_MAX && fmt[j]; ++j) pt_emit(s, (u8)fmt[j]);
            break;
        }
        char conv = fmt[i];
        u64 v;
        switch (conv) {
        case '%':
            pt_emit(s, '%');
            break;
        case 'c':
            v = NEXT_ARG();
            if (missing) { pt_emit(s, '?'); break; }
            if (!(flags & F_LEFT)) pt_pad(s, ' ', width - 1);
            pt_emit(s, (u8)v);
            if (flags & F_LEFT) pt_pad(s, ' ', width - 1);
            break;
        case 's':
            v = NEXT_ARG();
            if (missing) { pt_emit(s, '?'); break; }
            pt_string(s, (const char *)(uptr)v, width, prec, flags);
            break;
        case 'd': case 'i': {
            v = NEXT_ARG();
            if (missing) { pt_emit(s, '?'); break; }
            s64 sv = size == 64 ? (s64)v : size == 16 ? (s64)(short)v : size == 8 ? (s64)(signed char)v : (s64)(s32)v;
            u64 mag = sv < 0 ? (u64)0 - (u64)sv : (u64)sv;
            pt_number(s, mag, sv < 0, 10, 0, width, prec, flags, 0);
            break;
        }
        case 'u': case 'o': case 'x': case 'X':
            v = NEXT_ARG();
            if (missing) { pt_emit(s, '?'); break; }
            if (size == 32) v &= 0xffffffffULL;
            else if (size == 16) v &= 0xffffULL;
            else if (size == 8) v &= 0xffULL;
            pt_number(s, v, 0, conv == 'u' ? 10 : conv == 'o' ? 8 : 16, conv == 'X', width, prec, flags & ~(u32)(F_PLUS | F_SPACE),
                      (flags & F_ALT) && v ? (conv == 'x' ? "0x" : conv == 'X' ? "0X" : conv == 'o' ? "0" : 0) : 0);
            break;
        case 'p':
            v = NEXT_ARG();
            if (missing) { pt_emit(s, '?'); break; }
            pt_number(s, v, 0, 16, 0, width, prec, flags & ~(u32)(F_PLUS | F_SPACE), "0x");
            break;
        default:                                       /* unknown: print the spec as written */
            for (u32 j = start; j <= i; ++j) pt_emit(s, (u8)fmt[j]);
            break;
        }
#undef NEXT_ARG
    }
}

/* Formats with a small argument list of its own (header lines). */
static void pt_line(struct pt_sink *s, const char *fmt, u64 a, u64 b) {
    u64 args[2] = {a, b};
    pt_format(s, fmt, args, 2);
}

static int pt_view_from_vinfo(const struct vc_info *v, struct pt_view *out) {
    u32 depth = v->v_depth & 0xff, w = v->v_width, h = v->v_height, rb = v->v_rowbytes;
    uptr base = v->v_baseaddr;
    if (!base || (base & 3) || !PT_READABLE(base)) return 0;
    if (depth != 32 && depth != 30) return 0;        /* 4-byte pixels; white/black are the same in both formats */
    if (w < 160 || w > 4096 || h < 160 || h > 8192) return 0;
    if (rb < w * 4 || rb > 65536 || (rb & 3)) return 0;
    out->base = (volatile u32 *)base;
    out->width = w;
    out->height = h;
    out->pitch = rb / 4;
    return 1;
}

static void pt_canvas_init(struct pt_canvas *c, const struct pt_view *view) {
    c->view = *view;
    u32 scale = view->width / 270;                   /* 1080 px -> 4: 24 x 40 px cells, 44 x 47 characters */
    if (scale < 1) scale = 1;
    if (scale > 8) scale = 8;
    c->scale = scale;
    c->x0 = 2 * scale;
    c->y0 = 4 * scale;
    c->cols = (view->width - 2 * c->x0) / (PT_CELL_W * scale);
    c->rows = (view->height - 2 * c->y0) / (PT_CELL_H * scale);
    c->col = c->row = 0;
}

struct pt_panic_info {
    const char *fmt;
    const u64 *slots;
    u32 nslots;
    uptr slide, caller, reason;
    int exception;
};

/* Exception panics: the faulting frame's fp is format argument 34 ("...x28: %llx fp: %llx lr: ..."). Walk the
 * frame-pointer chain on the kernel stack and print up to PT_BT_MAX unslid return addresses, two per line. Each step
 * must stay kernel-readable, 8-byte aligned, move up the stack and stay within PT_BT_SPAN of the first frame. */
#define PT_EXC_FP_SLOT 34u
#define PT_BT_MAX 10
#define PT_BT_SPAN 0x10000u
static void pt_backtrace(struct pt_sink *s, u64 fp, uptr slide) {
    u64 start = fp, ret[PT_BT_MAX];
    int n = 0;
    while (n < PT_BT_MAX) {
        if (!PT_READABLE(fp) || (fp & 7) || fp - start > PT_BT_SPAN) break;
        u64 next = ((const u64 *)(uptr)fp)[0], lr = ((const u64 *)(uptr)fp)[1];
        if ((lr >> 48) != 0xffff) break;      /* a return address is printed, never read: kernel VA only */
        ret[n++] = lr - slide;
        if (next <= fp) break;
        fp = next;
    }
    for (int i = 0; i < n; i += 2) {
        if (i + 1 < n) pt_line(s, "bt  0x%016llx 0x%016llx\n", ret[i], ret[i + 1]);
        else pt_line(s, "bt  0x%016llx\n", ret[i], 0);
    }
}

static void pt_draw(const struct pt_view *view, const struct pt_panic_info *p) {
    struct pt_canvas c;
    pt_canvas_init(&c, view);
    for (u32 y = 0; y < view->height; ++y) {
        volatile u32 *line = view->base + (uptr)y * view->pitch;
        for (u32 x = 0; x < view->width; ++x) line[x] = PT_BLACK;
    }
    struct pt_sink s = {&c, 0, 0, 0, PT_OUT_MAX};
    pt_format(&s, "PANIC  (plusra1n io_panic text)\n", 0, 0);
    pt_line(&s, "fmt    0x%016llx\ncaller 0x%016llx\n", (u64)(uptr)p->fmt - p->slide, p->caller - p->slide);
    pt_line(&s, "slide  0x%llx  reason %u\n", p->slide, (u32)p->reason);
    if (p->exception && p->slots && p->nslots >= 3)
        pt_line(&s, "pc     0x%016llx\nlr     0x%016llx  (unslid)\n", p->slots[1] - p->slide, p->slots[2] - p->slide);
    if (p->exception && p->slots && p->nslots > PT_EXC_FP_SLOT)
        pt_backtrace(&s, p->slots[PT_EXC_FP_SLOT], p->slide);
    pt_emit(&s, '\n');
    s.budget = PT_OUT_MAX;
    pt_format(&s, p->fmt, p->slots, p->nslots);
    s.budget = 64;
    pt_format(&s, "\n\n[held: b . with interrupts masked]", 0, 0);
#ifndef PT_HOST_TEST
    __asm__ volatile("dsb sy" ::: "memory");
#endif
}

/* Re-entry guard without writable state: a fault inside this code panics again, and the nested panic reaches us with a
 * frame of the faulting renderer somewhere up the frame-pointer chain. Walk at most 16 kernel frames. */
static int pt_reentered(uptr slide, const struct pt_config *cfg) {
#ifdef PT_HOST_TEST
    (void)slide; (void)cfg;
    return 0;
#else
    uptr fp = (uptr)__builtin_frame_address(0);
    for (int i = 0; i < 16; i++) {
        if (!PT_READABLE(fp) || (fp & 7)) return 0;
        uptr next = ((const uptr *)fp)[0], lr = ((const uptr *)fp)[1];
        if (lr - slide - cfg->start < cfg->size) return 1;
        if (next <= fp) return 0;
        fp = next;
    }
    return 0;
#endif
}

/* The dispatcher's `bl` target (via _pt_entry). Returns 0 to fall back to the stripes; never returns otherwise. */
int pt_panic(const char *fmt, const void *va_list_ptr, uptr reason, const void *ctx, u64 options, const void *data,
             uptr caller) {
    (void)ctx; (void)options; (void)data;
    const struct pt_config *cfg = pt_config();
    uptr slide = (uptr)cfg - cfg->self;
    if (pt_reentered(slide, cfg)) return 0;
    struct pt_view view;
    if (!pt_view_from_vinfo((const struct vc_info *)(uptr)(cfg->vinfo + slide), &view)) return 0;
    struct pt_panic_info p = {fmt, 0, 0, slide, caller, reason, 0};
    if (va_list_ptr && PT_READABLE(va_list_ptr) && !((uptr)va_list_ptr & 7)) {
        uptr args = *(const uptr *)va_list_ptr;
        if (PT_READABLE(args) && !(args & 7)) { p.slots = (const u64 *)args; p.nslots = PT_ARGS_MAX; }
    }
    p.exception = fmt && (uptr)fmt - slide == cfg->exception_format;
    /* A fault in this code panics again (a kernel exception panic): leave that one to the stripes. */
    if (p.exception && p.slots && p.slots[1] - slide - cfg->start < cfg->size) return 0;
    pt_draw(&view, &p);
#ifdef PT_HOST_TEST
    return 1;
#else
    pt_hold();
#endif
}

#ifdef PT_HOST_TEST
PT_EXPORT u32 pt_host_format(const char *fmt, const u64 *slots, u32 nslots, char *out, u32 cap) {
    struct pt_sink s = {0, out, 0, cap, PT_OUT_MAX};
    if (cap) out[0] = 0;
    pt_format(&s, fmt, slots, nslots);
    return s.len;
}
PT_EXPORT int pt_host_view(const struct vc_info *v, u32 *geometry) {
    struct pt_view view;
    if (!pt_view_from_vinfo(v, &view)) return 0;
    struct pt_canvas c;
    pt_canvas_init(&c, &view);
    geometry[0] = c.scale; geometry[1] = c.x0; geometry[2] = c.y0; geometry[3] = c.cols; geometry[4] = c.rows;
    return 1;
}
/* cfg holds link VAs; this places the record so that runtime = link + slide, as in the kernel. */
PT_EXPORT int pt_host_panic(const struct pt_config *cfg, uptr slide, const char *fmt, const void *va_list_ptr,
                            uptr reason, uptr caller) {
    pt_host_config = *cfg;
    pt_host_config.self = (uptr)&pt_host_config - slide;
    return pt_panic(fmt, va_list_ptr, reason, 0, 0, 0, caller);
}
PT_EXPORT const u8 *pt_host_font(void) { return &pt_font[0][0]; }
#endif
