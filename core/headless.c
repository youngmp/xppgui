/*
 * headless.c -- replaces XPP's own dialog windows with requests to the
 * host GUI, and exposes XPP's state to the GUI.
 *
 * The functions below take over from the originals of the same name,
 * which build_core.py renames to <name>__xpp_orig in the copied sources
 * (the menu handlers themselves are untouched, so every command runs
 * XPP's own code):
 *
 *   pop_up_list, two_choice_x, respond_box, message_box, do_string_box_x,
 *   new_string_x, get_dialog_x, do_choice_box, file_selector_x, plintf,
 *   do_events, and exit() (redirected with a macro).
 *
 * Each dialog first looks at the event queue: if key presses are already
 * waiting (the user typed ahead on the plot, or a menu-bar item sent a key
 * sequence such as "u m c" for Numerics > Method > CVODE), those keys are
 * the answer, as in XPP.  Only when nothing is queued does the host show
 * its own dialog.  A running script (File > Do script) answers before both.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <setjmp.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/keysym.h>

#include "xpp_host.h"
#include "struct.h"
#include "init_conds.h"
#include "browse.h"
#include "auto_x11.h"
#include "xpplim.h"
#include "shoot.h"

/* room for a file name in XPP's callers of file_selector */
#define MAX_FILE 256
#define MAX_TABLE_FILE 128
#define ESCK 27
#define FINEK 13
#define BKSPK 8
#define DONE_ALL 2
#define FORGET_ALL 0
#define PARAMBOX 1
#define ICBOX 2

/* ---- XPP globals used here ------------------------------------------ */
extern Display *display;
extern Window main_win, draw_win, command_pop, info_pop;
extern int help_menu;
extern int XPPVERBOSE;
extern FILE *logfile;
extern int RunImmediately;
extern int NUPAR, NODE, NEQ, NMarkov, METHOD, NLINES;
extern char upar_names[MAXPAR][11], uvar_names[MAXODE][12];
extern char *ode_names[MAXODE];
extern int EqType[MAXODE];
extern char *save_eqn[];
extern double last_ic[MAXODE];
extern char delay_string[MAXODE][80];
extern BC_STRUCT my_bc[MAXODE];
extern BoxList ICBox, ParamBox, DelayBox, BCBox;
extern PAR_SLIDER my_par_slide[3];
extern BROWSER my_browser;
extern AUTOWIN AutoW;
extern GRAPH graph[MAXPOP];
extern int DCURX, DCURY;
extern char this_file[];
extern struct {
  Window base, up, down, list, main, close;
  int istart, nlines, flag;
} eq_list;

typedef struct {
  Window base, title;
  Window w[25];
  char key[25];
  char **names;
  char **hints;
  int n, visible;
} MENUDEF;
extern MENUDEF my_menus[3];

typedef struct { char **list; int n; } SCRBOX_LIST;
extern SCRBOX_LIST scrbox_list[];

extern int xpp_in_main_loop;
int xpp_peek_event(XEvent *ev);
void xpp_next_event(XEvent *ev);
int xpp_has_close(Window w);   /* added to pop_list.c by build_core.py */

void do_expose(XEvent ev);
int get_key_press(XEvent *ev);
void xpp_events(XEvent report, int min_wid, int min_hgt);
void blank_screen(Window w);
void help(void);
void run_the_commands(int com);
void do_main(int argc, char **argv);
void load_entire_box(BoxList *b);
void set_value_from_box(BoxList *b, int i);
void redraw_params(void);
void redraw_ics(void);
void redraw_bcs(void);
void redraw_delays(void);
void run_now(void);
void set_default_params(void);
void set_default_ics(void);
int set_val(char *, double);
int get_val(char *, double *);
void clr_all_scrns(void);
void redraw_dfield(void);
void create_new_cline(void);
void draw_label(Window w);
void re_evaluate_kernels(void);
void redo_all_fun_tables(void);
void do_init_delay(double big);
extern double DELAY;
extern int SuppressBounds;
void set_edit_params(BoxList *b, int i, char *string);
void add_edit_float(BoxList *b, int i, double z);
void reset_sliders(void);
void set_slide_pos(PAR_SLIDER *p);
void redraw_slide(PAR_SLIDER *p);
int find_user_name(int type, char *oname);
Window make_plain_window(Window root, int x, int y, int width, int height, int bw);

/* ---- host plumbing ---------------------------------------------------- */
static xpp_host_fn g_host = NULL;
static jmp_buf g_exit_jmp;
static int g_have_jmp = 0;
static int g_exit_code = 0;

XPP_API void xpp_set_host(xpp_host_fn fn) { g_host = fn; }

static int ask(xpp_req *r) { return g_host ? g_host(r) : 0; }

int xpp_host_wait(int in_main)
{
  xpp_req r;
  if (!g_host) return 0;
  memset(&r, 0, sizeof r);
  r.kind = REQ_WAIT; r.n = in_main;
  g_host(&r);
  return 1;
}
void xpp_host_wake(void) {}
void xpp_host_bell(void)
{ xpp_req r; memset(&r, 0, sizeof r); r.kind = REQ_BELL; ask(&r); }
void xpp_host_window_gone(unsigned long w)
{ xpp_req r; memset(&r, 0, sizeof r); r.kind = REQ_GONE; r.win = w; ask(&r); }

void xpp_exit(int code)
{
  xpp_req r;
  memset(&r, 0, sizeof r);
  r.kind = REQ_EXIT; r.n = code;
  ask(&r);
  g_exit_code = code;
  if (g_have_jmp) longjmp(g_exit_jmp, 1);
  exit(code);
}

/* Runs XPP (do_main) with the given arguments on the calling thread.
   Returns when XPP calls exit(); the result is XPP's exit code. */
XPP_API int xpp_main(int argc, char **argv)
{
  g_have_jmp = 1;
  if (setjmp(g_exit_jmp) == 0) {
    do_main(argc, argv);
    g_exit_code = 0;
  }
  g_have_jmp = 0;
  return g_exit_code;
}

/* ---- scripts (xpp_script.c) ------------------------------------------- */
int script_is_active(void);
int script_poll(int *ms, XEvent *ev);
void script_start(void);
void script_set_top(int flag);
int script_message(const char *msg);
int script_take_text(const char *label, char *buf, int cap);
int script_take_choice(const char *prompt, const char *key, int *index);
int script_take_form(const char *title, int n, char **names, char *vals, int stride);
void rec_menu_key(int ch);
void xpp_nap_ms(int ms);

/* the next key a running script types, or -1 */
static int script_key(void)
{
  XEvent ev;
  int ms = 0, r;
  while (script_is_active()) {
    r = script_poll(&ms, &ev);
    if (r == 0) break;              /* paused: a person answers */
    if (r == 2) xpp_nap_ms(ms > 20 ? 20 : ms);
    if (r == 3 && ev.type == KeyPress) return get_key_press(&ev);
  }
  return -1;
}

/* ---- type-ahead ------------------------------------------------------- */
/* Consume queued events up to the first key press, handling exposes on
   the way.  Returns the key (as get_key_press reports it) or -1. */
static int queued_key(void)
{
  XEvent ev, keep[64];
  int nkeep = 0, key = -1, i;
  while (xpp_peek_event(&ev)) {
    XNextEvent(display, &ev);
    if (ev.type == Expose || ev.type == MapNotify) { do_expose(ev); continue; }
    if (ev.type == KeyPress) { key = get_key_press(&ev); break; }
    if (ev.type == ConfigureNotify && nkeep < 64) keep[nkeep++] = ev;
  }
  for (i = 0; i < nkeep; i++) XSendEvent(display, keep[i].xany.window, False, 0, &keep[i]);
  return key >= 0 ? key : script_key();
}

/* ---- replacements for XPP's dialogs ---------------------------------- */
int pop_up_list(Window *root, char *title, char **list, char *key, int n, int max,
                int def, int x, int y, char **hints, Window hwin, char *httxt)
{
  xpp_req r;
  int v = queued_key();
  (void)root; (void)max; (void)x; (void)y; (void)hwin; (void)httxt;
  if (v < 0) {
    memset(&r, 0, sizeof r);
    r.kind = REQ_POPUP; r.title = title; r.items = list; r.keys = key;
    r.n = n; r.def = def; r.hints = hints;
    r.result = ESCK;
    ask(&r);
    v = r.result;
  }
  if (v == FINEK && def >= 0 && def < n) v = (int)key[def];
  rec_menu_key(v);
  return v;
}

int two_choice_x(char *choice1, char *choice2, char *string, char *key, int x, int y,
               Window w, char *title)
{
  xpp_req r;
  int v, i = 0;
  (void)x; (void)y; (void)w;
  v = script_take_choice(string, key, &i);
  if (v == 1 && key) return key[i];
  if (v == -1) return key ? key[1] : 0;
  v = queued_key();
  if (v >= 0) return v;
  memset(&r, 0, sizeof r);
  r.kind = REQ_TWO; r.s1 = choice1; r.s2 = choice2; r.msg = string; r.keys = key;
  r.title = title;
  r.result = key ? key[1] : 0;
  ask(&r);
  return r.result;
}

void respond_box(char *button, char *message)
{
  xpp_req r;
  if (script_message(message) || queued_key() >= 0) return;
  memset(&r, 0, sizeof r);
  r.kind = REQ_RESPOND; r.s1 = button; r.msg = message;
  ask(&r);
}

void message_box(Window *w, int x, int y, char *message)
{
  xpp_req r;
  *w = make_plain_window(main_win, x, y, 10, 10, 0);
  memset(&r, 0, sizeof r);
  r.kind = REQ_MESSAGE; r.msg = message; r.win = *w;
  ask(&r);
}

/* one-line prompt on XPP's command line; edits `value` in place */
int new_string_x(char *name, char *value)
{
  xpp_req r;
  char buf[256];
  int k = script_take_text(name, value, 80);
  if (k) return k == 1;
  k = queued_key();
  if (k >= 0) {
    /* typed ahead: edit like XPP's command line until Enter or Esc */
    size_t n;
    strncpy(buf, value, 255); buf[255] = 0;
    for (;;) {
      if (k == ESCK) return 0;
      if (k == FINEK) { strcpy(value, buf); return 1; }
      n = strlen(buf);
      if (k == BKSPK || k == 127) { if (n) buf[n - 1] = 0; }
      else if (k >= 32 && k < 127 && n < 254) { buf[n] = (char)k; buf[n + 1] = 0; }
      k = queued_key();
      if (k < 0) {
        /* ran out of type-ahead: finish the edit in the host prompt */
        memset(&r, 0, sizeof r);
        r.kind = REQ_STRING; r.msg = name; r.value = buf; r.valsize = 256;
        if (!ask(&r) || !r.result) return 0;   /* cancelled: leave value alone */
        strcpy(value, buf);
        return 1;
      }
    }
  }
  memset(&r, 0, sizeof r);
  strncpy(buf, value, 255); buf[255] = 0;
  r.kind = REQ_STRING; r.msg = name; r.value = buf; r.valsize = 256;
  if (ask(&r) && r.result) { strcpy(value, buf); return 1; }
  return 0;
}

int do_string_box_x(int n, int row, int col, char *title, char **names, char values[][25], int maxchar)
{
  xpp_req r;
  int k = script_take_form(title, n, names, (char *)values, 25);
  (void)row; (void)col;
  if (k) return k == 1 ? DONE_ALL : FORGET_ALL;
  k = queued_key();
  if (k == ESCK) return FORGET_ALL;
  if (k == FINEK) return DONE_ALL;
  memset(&r, 0, sizeof r);
  r.kind = REQ_SBOX; r.title = title; r.items = names; r.n = n;
  r.values = (char *)values; r.stride = 25; r.maxchar = maxchar;
  r.result = FORGET_ALL;
  ask(&r);
  return r.result;
}

int get_dialog_x(char *wname, char *name, char *value, char *ok, char *cancel, int max)
{
  xpp_req r;
  char buf[256];
  int k = script_take_text(name, value, max + 1);
  if (k) return k == 1 ? DONE_ALL : FORGET_ALL;
  k = queued_key();
  if (k == ESCK) return FORGET_ALL;
  if (k == FINEK) return DONE_ALL;
  memset(&r, 0, sizeof r);
  strncpy(buf, value, 255); buf[255] = 0;
  r.kind = REQ_DIALOG; r.title = wname; r.msg = name; r.value = buf; r.valsize = 256;
  r.s1 = ok; r.s2 = cancel; r.maxchar = max;
  r.result = FORGET_ALL;
  ask(&r);
  if (r.result == DONE_ALL || r.result == 1) strcpy(value, buf);
  return r.result;
}

int do_choice_box(Window root, char *wname, int n, int mcc, char **names, int *check, int type)
{
  xpp_req r;
  int k = queued_key();
  (void)root; (void)mcc;
  if (k == ESCK) return FORGET_ALL;
  if (k == FINEK) return DONE_ALL;
  memset(&r, 0, sizeof r);
  r.kind = REQ_CHOICE; r.title = wname; r.n = n; r.items = names; r.checks = check;
  r.def = type;
  r.result = FORGET_ALL;
  ask(&r);
  return r.result;
}

int file_selector_x(char *title, char *file, char *wild)
{
  xpp_req r;
  char buf[1024];
  int k = script_take_text(title, file, 200);
  if (k) return k == 1;
  k = queued_key();
  if (k == ESCK) return 0;
  memset(&r, 0, sizeof r);
  strncpy(buf, file, 1023); buf[1023] = 0;
  r.kind = REQ_FILE; r.title = title; r.value = buf; r.valsize = 1024; r.s1 = wild;
  ask(&r);
  if (!r.result) return 0;
  if (strlen(buf) >= (strcmp(title, "Load table") == 0 ? MAX_TABLE_FILE : MAX_FILE)) {
    respond_box("OK", "That file's path is too long for XPP. Use a folder nearer the top of the disk.");
    return 0;
  }
  strcpy(file, buf);
  return 1;
}

extern int xpp_output_captured;

int plintf(char *fmt, ...)
{
  char buf[4096];
  int nchar;
  va_list ap;
  xpp_req r;
  if (!XPPVERBOSE) return 0;
  va_start(ap, fmt);
  nchar = vsnprintf(buf, sizeof buf, fmt, ap);
  va_end(ap);
  if (logfile && logfile != stdout) { fputs(buf, logfile); fflush(logfile); }
  if (xpp_output_captured) {
    /* same stream as XPP's printf output, so the console keeps the order */
    fputs(buf, stdout);
  } else if (g_host) {
    memset(&r, 0, sizeof r);
    r.kind = REQ_LOG; r.msg = buf;
    ask(&r);
  } else {
    fputs(buf, stdout); fflush(stdout);
  }
  return nchar;
}

/* XPP's main loop, unchanged except that it flags when it is idle */
void do_events(unsigned int min_wid, unsigned int min_hgt)
{
  XEvent report;
  blank_screen(main_win);
  help();
  if (RunImmediately == 1) {
    run_the_commands(4);
    RunImmediately = 0;
  }
  script_start();
  for (;;) {
    xpp_in_main_loop = 1;
    script_set_top(1);
    xpp_next_event(&report);     /* also runs scripts and window closing */
    script_set_top(0);
    xpp_in_main_loop = 0;
    xpp_events(report, (int)min_wid, (int)min_hgt);
  }
}

/* ---- state for the GUI (call only while XPP is idle) ------------------ */
XPP_API unsigned long xpp_named_window(const char *name)
{
  int i;
  static const struct { const char *n; } dummy = { 0 };
  (void)dummy;
#define W(s, v) if (strcmp(name, s) == 0) return (unsigned long)(v)
  W("main", main_win); W("draw", draw_win); W("command", command_pop); W("info", info_pop);
  W("ic.base", ICBox.base); W("ic.ok", ICBox.ok); W("ic.go", ICBox.go);
  W("ic.cancel", ICBox.cancel); W("ic.def", ICBox.def); W("ic.xvt", ICBox.xvt);
  W("ic.pp", ICBox.pp); W("ic.arr", ICBox.arr);
  W("par.base", ParamBox.base); W("par.ok", ParamBox.ok); W("par.go", ParamBox.go);
  W("par.def", ParamBox.def);
  W("bc.base", BCBox.base); W("delay.base", DelayBox.base);
  W("eq.base", eq_list.base);
  W("auto.base", AutoW.base); W("auto.canvas", AutoW.canvas); W("auto.axes", AutoW.axes);
  W("auto.numerics", AutoW.numerics); W("auto.grab", AutoW.grab); W("auto.run", AutoW.run);
  W("auto.clear", AutoW.clear); W("auto.redraw", AutoW.redraw); W("auto.per", AutoW.per);
  W("auto.info", AutoW.info); W("auto.param", AutoW.param); W("auto.file", AutoW.file);
  W("auto.abort", AutoW.abort); W("auto.stab", AutoW.stab); W("auto.hint", AutoW.hint);
  W("auto.kill", AutoW.kill);
  W("browser.base", my_browser.base); W("browser.find", my_browser.find);
  W("browser.up", my_browser.up); W("browser.down", my_browser.down);
  W("browser.pgup", my_browser.pgup); W("browser.pgdn", my_browser.pgdn);
  W("browser.home", my_browser.home); W("browser.end", my_browser.end);
  W("browser.left", my_browser.left); W("browser.right", my_browser.right);
  W("browser.first", my_browser.first); W("browser.last", my_browser.last);
  W("browser.restore", my_browser.restore); W("browser.write", my_browser.write);
  W("browser.get", my_browser.get); W("browser.close", my_browser.close);
  W("browser.load", my_browser.load); W("browser.repl", my_browser.repl);
  W("browser.unrepl", my_browser.unrepl); W("browser.table", my_browser.table);
  W("browser.addcol", my_browser.addcol); W("browser.delcol", my_browser.delcol);
  W("browser.main", my_browser.main);
#undef W
  for (i = 0; i < 3; i++) {
    char s[32];
    sprintf(s, "slider%d.top", i); if (strcmp(name, s) == 0) return my_par_slide[i].top;
    sprintf(s, "slider%d.go", i); if (strcmp(name, s) == 0) return my_par_slide[i].go;
    sprintf(s, "slider%d.slide", i); if (strcmp(name, s) == 0) return my_par_slide[i].slide;
  }
  return 0;
}

XPP_API int xpp_graph_windows(unsigned long *buf, int max, int *current)
{
  int i, n = 0;
  *current = -1;
  for (i = 0; i < MAXPOP && n < max; i++)
    if (graph[i].Use) {
      if (graph[i].w == draw_win) *current = n;
      buf[n++] = graph[i].w;
    }
  return n;
}

XPP_API const char *xpp_file_name(void) { return this_file; }

/* menu panel on the left of XPP's main window (main / file / numerics) */
XPP_API int xpp_menu_state(void) { return help_menu; }
XPP_API int xpp_menu_size(int m) { return (m >= 0 && m < 3) ? my_menus[m].n : 0; }
XPP_API int xpp_menu_entry(int m, int i, char *key, const char **name, const char **hint)
{
  if (m < 0 || m > 2 || i < 0 || i >= my_menus[m].n) return 0;
  /* names[0] is the menu title; key[i] and hints[i] go with names[i+1] */
  *key = my_menus[m].key[i];
  *name = my_menus[m].names[i + 1];
  *hint = my_menus[m].hints ? my_menus[m].hints[i] : "";
  return 1;
}

/* parameter / IC / BC / delay boxes */
static BoxList *box(int t)
{
  switch (t) { case 0: return &ICBox; case 1: return &ParamBox; case 2: return &BCBox; case 3: return &DelayBox; }
  return NULL;
}
XPP_API int xpp_box_n(int t) { BoxList *b = box(t); return b ? b->n : 0; }
XPP_API const char *xpp_box_name(int t, int i)
{
  switch (t) {
  case 0: case 3: return uvar_names[i];
  case 1: return upar_names[i];
  case 2: return my_bc[i].name;
  }
  return "";
}
/* the shortest text that reads back as exactly z: 0.07, not 0.07000000000000001 */
static void number_text(char *buf, double z)
{
  int p;
  for (p = 6; p <= 17; p++) {
    sprintf(buf, "%.*g", p, z);
    if (strtod(buf, NULL) == z) return;
  }
}
XPP_API const char *xpp_box_value(int t, int i)
{
  BoxList *b = box(t);
  double z;
  static char buf[64];
  if (!b || i < 0 || i >= b->n) return "";
  /* refresh numeric boxes from the live values */
  if (t == 0) { number_text(buf, last_ic[i]); return buf; }
  if (t == 1) { get_val(upar_names[i], &z); number_text(buf, z); return buf; }
  return b->value[i];
}
XPP_API void xpp_box_set(int t, int i, const char *s)
{
  BoxList *b = box(t);
  if (!b || i < 0 || i >= b->n) return;
  set_edit_params(b, i, (char *)s);
}
/* what Enter does in one of the box's fields */
XPP_API void xpp_box_commit(int t, int i, const char *s)
{
  BoxList *b = box(t);
  if (!b || i < 0 || i >= b->n) return;
  set_edit_params(b, i, (char *)s);
  set_value_from_box(b, i);
  if (t == 0 || t == 1) reset_sliders();
}
/* what the box's Ok/Go buttons do */
XPP_API void xpp_box_apply(int t, int go)
{
  BoxList *b = box(t);
  if (!b) return;
  load_entire_box(b);
  redraw_params(); redraw_ics();
  if (go) run_now();
}
XPP_API void xpp_box_default(int t)
{
  if (t == 1) set_default_params();
  if (t == 0) set_default_ics();
}
XPP_API int xpp_ic_checked(int i) { return ICBox.isck ? ICBox.isck[i] : 0; }
XPP_API void xpp_ic_set_checked(int i, int v) { if (ICBox.isck) ICBox.isck[i] = v; }

/* the three parameter sliders */
XPP_API int xpp_slider_get(int i, char *name, double *lo, double *hi, double *val)
{
  PAR_SLIDER *p;
  if (i < 0 || i > 2) return 0;
  p = &my_par_slide[i];
  strcpy(name, p->parname); *lo = p->lo; *hi = p->hi; *val = p->val;
  return p->use;
}
/* same checks and effects as XPP's "Set Sliders" dialog */
XPP_API int xpp_slider_set(int i, const char *name, double lo, double hi, double val)
{
  PAR_SLIDER *p;
  int st;
  if (i < 0 || i > 2) return 0;
  p = &my_par_slide[i];
  if (!name || !name[0]) { p->use = 0; return 1; }
  st = find_user_name(PARAMBOX, (char *)name);
  if (st == -1) {
    st = find_user_name(ICBOX, (char *)name);
    if (st == -1) return -1;
    p->type = ICBOX;
  } else p->type = PARAMBOX;
  p->index = st;
  if (val < lo || val > hi || hi <= lo) return -2;
  p->val = val; p->hi = hi; p->lo = lo;
  strcpy(p->parname, name);
  set_val(p->parname, val);
  if (p->type == ICBOX) last_ic[p->index] = val;
  redraw_params(); redraw_ics();
  p->use = 1;
  set_slide_pos(p); redraw_slide(p);
  return 1;
}
/* dragging (live=1) or releasing (live=0) the slider, as XPP does */
XPP_API void xpp_slider_move(int i, double val, int live)
{
  PAR_SLIDER *p;
  int sp = SuppressBounds;
  if (i < 0 || i > 2) return;
  p = &my_par_slide[i];
  if (!p->use) return;
  if (val < p->lo) val = p->lo;
  if (val > p->hi) val = p->hi;
  p->val = val;
  set_slide_pos(p);
  set_val(p->parname, p->val);
  if (p->type == ICBOX) last_ic[p->index] = p->val;
  if (live) {
    clr_all_scrns(); redraw_dfield(); create_new_cline(); draw_label(draw_win);
    SuppressBounds = 1; run_now(); SuppressBounds = sp;
  } else {
    redraw_ics(); redraw_params();
  }
}
XPP_API void xpp_slider_go(int i) { if (i >= 0 && i < 3 && my_par_slide[i].use) run_now(); }

/* equations window */
XPP_API int xpp_neq(void) { return NEQ; }
XPP_API int xpp_node(void) { return NODE; }
XPP_API int xpp_eq_line(int i, char *out, int max)
{
  char fstr[16];
  if (i < 0 || i >= NEQ) return 0;
  if (i < NODE && METHOD > 0) strcpy(fstr, "d%s/dT=%s");
  if (i < NODE && METHOD == 0) strcpy(fstr, "%s(n+1)=%s");
  if (i < NODE && EqType[i] == 1) strcpy(fstr, "%s(t)=%s");
  if (i >= NODE) strcpy(fstr, "%s=%s");
  snprintf(out, max, fstr, uvar_names[i], ode_names[i] ? ode_names[i] : "");
  return 1;
}
XPP_API int xpp_source_lines(void) { return NLINES; }
XPP_API const char *xpp_source_line(int i) { return (i >= 0 && i < NLINES && save_eqn[i]) ? save_eqn[i] : ""; }

/* data browser */
XPP_API int xpp_browser_info(int *maxrow, int *maxcol, int *row0, int *col0)
{
  *maxrow = my_browser.maxrow; *maxcol = my_browser.maxcol;
  *row0 = my_browser.row0; *col0 = my_browser.col0;
  return my_browser.dataflag;
}
XPP_API const char *xpp_browser_colname(int c)
{
  if (c == 0) return "Time";
  if (c - 1 >= 0 && c - 1 < NEQ) return uvar_names[c - 1];
  return "";
}
XPP_API int xpp_browser_column(int c, int start, int n, double *out)
{
  int i, k = 0;
  if (!my_browser.data || c < 0 || c >= my_browser.maxcol) return 0;
  for (i = start; i < start + n && i < my_browser.maxrow; i++) out[k++] = my_browser.data[c][i];
  return k;
}
XPP_API void xpp_browser_set_row0(int r)
{
  if (r < 0) r = 0;
  if (r >= my_browser.maxrow) r = my_browser.maxrow - 1;
  if (r < 0) r = 0;
  my_browser.row0 = r;
}

/* the name lists XPP's form fields pop up (0 T+vars, 1 vars, 2 pars, 3 vars+pars) */
XPP_API int xpp_name_list(int k, int i, const char **name)
{
  if (k < 0 || k > 3 || i < 0 || i >= scrbox_list[k].n) return 0;
  *name = scrbox_list[k].list[i];
  return 1;
}
XPP_API int xpp_name_list_n(int k) { return (k >= 0 && k <= 3) ? scrbox_list[k].n : 0; }

/* The user closed window w with its title-bar button.  XPP turns this into a
   click on the button that dismisses the window (Close, Cancel, ...).
   Returns 0 if XPP has no such button for it. */
extern Atom deleteWindowAtom;
XPP_API int xpp_push_close(unsigned long w)
{
  XEvent e;
  int i, known = xpp_has_close(w);
  for (i = 0; i < MAXPOP && !known; i++) known = graph[i].Use && graph[i].w == w;
  if (!known) return 0;
  memset(&e, 0, sizeof e);
  e.type = ClientMessage;
  e.xclient.format = 32;
  e.xclient.data.l[0] = (long)deleteWindowAtom;
  XSendEvent(display, w, False, 0, &e);
  return 1;
}

/* File > Help and File > .Xpprc fork a browser/editor in XPP; here the
   host opens them with the desktop's default application instead. */
void xpp_hlp(void)
{
  xpp_req r;
  char *h = getenv("XPPHELP");
  memset(&r, 0, sizeof r);
  r.kind = REQ_OPEN; r.msg = h ? h : ""; r.n = 0;
  ask(&r);
}

void edit_xpprc(void)
{
  xpp_req r;
  static char rc[1024];
  const char *home = getenv("HOME");
#ifdef _WIN32
  if (!home) home = getenv("USERPROFILE");
#endif
  snprintf(rc, sizeof rc, "%s/.xpprc", home ? home : ".");
  memset(&r, 0, sizeof r);
  r.kind = REQ_OPEN; r.msg = rc; r.n = 1;
  ask(&r);
}

/* IC box xvt / pp / arry buttons (plot the checked variables) */
void set_up_xvt(void);
void set_up_pp(void);
void set_up_arry(void);
XPP_API void xpp_ic_plot(int k)
{
  if (k == 0) set_up_xvt();
  if (k == 1) set_up_pp();
  if (k == 2) set_up_arry();
}

/* data browser buttons, by name, running XPP's own handlers */
void data_up(BROWSER *); void data_down(BROWSER *); void data_pgup(BROWSER *);
void data_pgdn(BROWSER *); void data_left(BROWSER *); void data_right(BROWSER *);
void data_home(BROWSER *); void data_end(BROWSER *); void data_first(BROWSER *);
void data_last(BROWSER *); void data_restore(BROWSER *); void data_write(BROWSER *);
void data_get(BROWSER *); void data_find(BROWSER *); void data_replace(BROWSER *);
void data_read(BROWSER *); void data_add_col(BROWSER *); void data_del_col(BROWSER *);
void data_unreplace(BROWSER *); void data_table(BROWSER *);
XPP_API int xpp_browser_action(const char *a)
{
  static const struct { const char *n; void (*f)(BROWSER *); } T[] = {
    {"up", data_up}, {"down", data_down}, {"pgup", data_pgup}, {"pgdn", data_pgdn},
    {"left", data_left}, {"right", data_right}, {"home", data_home}, {"end", data_end},
    {"first", data_first}, {"last", data_last}, {"restore", data_restore},
    {"write", data_write}, {"get", data_get}, {"find", data_find},
    {"replace", data_replace}, {"load", data_read}, {"addcol", data_add_col},
    {"delcol", data_del_col}, {"unreplace", data_unreplace}, {"table", data_table},
    {NULL, NULL}};
  int i;
  for (i = 0; T[i].n; i++)
    if (strcmp(a, T[i].n) == 0) { T[i].f(&my_browser); return 1; }
  return 0;
}

/* XPPAUT's version, "8.5.2" */
#define STR_(x) #x
#define STR(x) STR_(x)
XPP_API const char *xpp_version(void) { return STR(MYSTR1) "." STR(MYSTR2); }

XPP_API int xpp_get_value(const char *name, double *z) { return get_val((char *)name, z); }

/* XPP's -msstyle option swaps Enter and Tab in its form windows */
extern int MSStyle;
XPP_API int xpp_ms_style(void) { return MSStyle; }
