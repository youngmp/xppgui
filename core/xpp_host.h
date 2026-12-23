/*
 * xpp_host.h -- interface between the headless XPP core and its host
 * (the GUI).  The structs here are mirrored with ctypes in
 * xppgui/core.py; keep the two in sync.
 */
#ifndef XPP_HOST_H
#define XPP_HOST_H

#ifdef _WIN32
#define XPP_API __declspec(dllexport)
#else
#define XPP_API __attribute__((visibility("default")))
#endif

/* display-list primitive types */
enum { XOP_LINE = 1, XOP_POINT, XOP_RECT, XOP_FILLRECT, XOP_ARC, XOP_FILLARC, XOP_TEXT,
       XOP_FILLPOLY };

typedef struct {
  int type;
  int x, y, x2, y2, w, h, a1, a2;
  unsigned int fg;     /* 0xRRGGBB */
  short lw, dash;
  int font;            /* font id, see xpp_font_info */
  int text, tlen;      /* offset/length in the drawable's text pool; for
                          XOP_FILLPOLY the pool holds tlen/8 corners there,
                          as pairs of 32-bit ints relative to (x, y) */
} xpp_op;

typedef struct {
  unsigned long id, parent;
  int kind;            /* 1 window, 2 pixmap */
  int x, y, w, h, bw;
  unsigned int bg, border;
  int mapped, stack;
  long mask;
  int cursor;
  int nops, nxops, ntxt;
  unsigned int gen, serial;
  char title[128];
} xpp_winfo;

/* requests the core makes of the host */
enum {
  REQ_WAIT = 1,     /* nothing queued; n=1 when XPP is idle in its main loop */
  REQ_POPUP,        /* menu: title, n items, keys, hints, def -> result key */
  REQ_STRING,       /* one-line prompt: msg, value (in/out) -> 1 ok / 0 cancel */
  REQ_SBOX,         /* multi-field form: title, n names, values (stride) -> DONE_ALL/FORGET_ALL */
  REQ_TWO,          /* two buttons: msg, s1, s2, keys -> key */
  REQ_RESPOND,      /* message with one button: msg, s1 */
  REQ_DIALOG,       /* named dialog: title, msg, value, s1 ok, s2 cancel -> status */
  REQ_CHOICE,       /* check/radio list: title, n items, checks (in/out), def=type -> status */
  REQ_FILE,         /* file name: title, value (in/out), s1 wildcard -> 1/0 */
  REQ_LOG,          /* text written by plintf: msg */
  REQ_BELL,
  REQ_EXIT,         /* XPP called exit(n) */
  REQ_MESSAGE,      /* transient banner: msg, win (gone when win is destroyed) */
  REQ_GONE,         /* window destroyed: win */
  REQ_OPEN          /* open a help page or file in the desktop: msg = URL/path, n=1 edit */
};

typedef struct {
  int kind;
  int n, def, maxchar, stride, valsize;
  unsigned long win;
  const char *title, *msg, *s1, *s2, *keys;
  char **items, **hints;
  char *value;
  char *values;
  int *checks;
  int result;
} xpp_req;

typedef int (*xpp_host_fn)(xpp_req *);

/* implemented in headless.c */
int xpp_host_wait(int in_main);
void xpp_host_wake(void);
void xpp_host_bell(void);
void xpp_host_window_gone(unsigned long w);

#endif
