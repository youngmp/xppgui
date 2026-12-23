/*
 * nox11.c -- an in-process stand-in for the X server.
 *
 * XPPAUT talks to X11 through about eighty Xlib calls.  This file
 * implements every one of them without a display connection:
 *
 *   - windows, pixmaps, GCs, fonts and cursors are entries in a resource
 *     table, with the geometry, stacking, mapping and event masks XPP set;
 *   - every drawing call on a window or pixmap is appended to that
 *     drawable's display list (lines, points, rectangles, arcs, strings),
 *     which the GUI reads and paints with its own renderer;
 *   - drawing in GXxor mode (rubber bands, cross-hairs) goes to a separate
 *     overlay list and toggles: drawing the same primitive twice removes
 *     it, exactly as XOR does on screen;
 *   - XNextEvent/XPending read from a thread-safe event queue that the
 *     GUI fills (key presses, button presses, motion, resizes), and while
 *     the queue is empty XNextEvent calls back into the host so it can do
 *     work on the XPP thread and wait for input;
 *   - XGetImage rasterises the display list in software so XPP's GIF
 *     writers (kinescope, animator) still produce real pictures.
 *
 * The GUI thread only touches this state through the xpp_* functions at
 * the end of the file, which take the same lock as the Xlib entry points.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <math.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/keysym.h>
#include <X11/XKBlib.h>
#include "xpp_host.h"

void xpp_lock(void);
void xpp_unlock(void);
void xpp_nap_ms(int ms);
#define LOCK() xpp_lock()
#define UNLOCK() xpp_unlock()
#define nap_ms(ms) xpp_nap_ms(ms)

/* ------------------------------------------------------------------ */
/* resource table                                                      */
/* ------------------------------------------------------------------ */
enum { R_FREE = 0, R_WINDOW, R_PIXMAP, R_FONT, R_CURSOR };

typedef struct {
  int kind;
  /* windows and pixmaps */
  unsigned long parent;
  int x, y, w, h, bw, depth;
  unsigned long bg, border;
  int mapped, alive, stack;
  long mask;
  int cursor;
  char title[128];
  /* display list */
  xpp_op *ops; int nops, capops;
  xpp_op *xops; int nxops, capxops;
  char *txt; int ntxt, captxt;
  unsigned int gen;      /* bumped when the list is cleared */
  unsigned int serial;   /* bumped on any change */
  /* fonts */
  XFontStruct *fs; int fclass, fsize, fsymbol;
} Res;

static Res *R = NULL;
static int NR = 0, CAPR = 0;
static unsigned int g_dirty = 1;
static int g_stack = 0;
static Window g_focus = 0;

#define ROOT_ID 1

struct _XGC {
  XGCValues v;
  int ndash;
  char dashes[16];
};

static Res *res(unsigned long id)
{
  if (id == 0 || (long)id >= NR) return NULL;
  if (R[id].kind == R_FREE) return NULL;
  return &R[id];
}

static unsigned long new_res(int kind)
{
  if (NR >= CAPR) {
    CAPR = CAPR ? 2 * CAPR : 1024;
    R = (Res *)realloc(R, CAPR * sizeof(Res));
  }
  memset(&R[NR], 0, sizeof(Res));
  R[NR].kind = kind;
  R[NR].alive = 1;
  return (unsigned long)(NR++);
}

static void free_lists(Res *r)
{
  free(r->ops); free(r->xops); free(r->txt);
  r->ops = r->xops = NULL; r->txt = NULL;
  r->nops = r->capops = r->nxops = r->capxops = r->ntxt = r->captxt = 0;
}

/* ------------------------------------------------------------------ */
/* display list helpers                                                */
/* ------------------------------------------------------------------ */
static void bbox(const xpp_op *o, int *x0, int *y0, int *x1, int *y1)
{
  switch (o->type) {
  case XOP_LINE:
    *x0 = o->x < o->x2 ? o->x : o->x2; *x1 = o->x < o->x2 ? o->x2 : o->x;
    *y0 = o->y < o->y2 ? o->y : o->y2; *y1 = o->y < o->y2 ? o->y2 : o->y;
    break;
  case XOP_POINT:
    *x0 = *x1 = o->x; *y0 = *y1 = o->y; break;
  case XOP_TEXT:
    *x0 = o->x; *y0 = o->y - o->h; *x1 = o->x + o->w; *y1 = o->y + 2; break;
  default:
    *x0 = o->x; *y0 = o->y; *x1 = o->x + o->w; *y1 = o->y + o->h; break;
  }
}

static void list_clear(Res *r)
{
  r->nops = 0; r->ntxt = 0; r->nxops = 0;
  r->gen++; r->serial++; g_dirty++;
}

/* remove ops that lie entirely inside the rectangle (an area clear) */
static void list_clear_area(Res *r, int x, int y, int w, int h)
{
  int i, j = 0, a, b, c, d;
  if (x <= 0 && y <= 0 && x + w >= r->w && y + h >= r->h) { list_clear(r); return; }
  for (i = 0; i < r->nops; i++) {
    bbox(&r->ops[i], &a, &b, &c, &d);
    if (a >= x && b >= y && c <= x + w && d <= y + h) continue;
    r->ops[j++] = r->ops[i];
  }
  if (j != r->nops) { r->nops = j; r->gen++; }
  j = 0;
  for (i = 0; i < r->nxops; i++) {
    bbox(&r->xops[i], &a, &b, &c, &d);
    if (a >= x && b >= y && c <= x + w && d <= y + h) continue;
    r->xops[j++] = r->xops[i];
  }
  r->nxops = j;
  r->serial++; g_dirty++;
}

static int store_text(Res *r, const char *s, int n)
{
  int off = r->ntxt;
  if (r->ntxt + n + 1 > r->captxt) {
    r->captxt = (r->captxt + n + 1) * 2;
    r->txt = (char *)realloc(r->txt, r->captxt);
  }
  memcpy(r->txt + off, s, n);
  r->txt[off + n] = 0;
  r->ntxt += n + 1;
  return off;
}

static int same_op(const xpp_op *a, const xpp_op *b, const Res *r)
{
  if (a->type != b->type || a->x != b->x || a->y != b->y || a->x2 != b->x2 ||
      a->y2 != b->y2 || a->w != b->w || a->h != b->h || a->a1 != b->a1 ||
      a->a2 != b->a2)
    return 0;
  if (a->type == XOP_TEXT || a->type == XOP_FILLPOLY)
    return a->tlen == b->tlen && memcmp(r->txt + a->text, r->txt + b->text, a->tlen) == 0;
  return 1;
}

static void add_op(Drawable d, GC gc, xpp_op *o)
{
  Res *r = res(d);
  if (!r || (r->kind != R_WINDOW && r->kind != R_PIXMAP)) return;
  o->fg = gc ? (unsigned int)(gc->v.foreground & 0xffffff) : 0;
  o->lw = gc ? (short)gc->v.line_width : 0;
  o->dash = gc ? (short)(gc->v.line_style != LineSolid ? (gc->ndash ? gc->dashes[0] : 4) : 0) : 0;
  o->font = gc ? (short)gc->v.font : 0;
  if (gc && gc->v.function != GXcopy) {
    int i;
    for (i = r->nxops - 1; i >= 0; i--) {
      if (same_op(&r->xops[i], o, r)) {
        memmove(&r->xops[i], &r->xops[i + 1], (r->nxops - i - 1) * sizeof(xpp_op));
        r->nxops--;
        r->serial++; g_dirty++;
        return;
      }
    }
    if (r->nxops >= r->capxops) {
      r->capxops = r->capxops ? 2 * r->capxops : 64;
      r->xops = (xpp_op *)realloc(r->xops, r->capxops * sizeof(xpp_op));
    }
    r->xops[r->nxops++] = *o;
    r->serial++; g_dirty++;
    return;
  }
  /* a filled rectangle covering the whole drawable replaces everything */
  if (o->type == XOP_FILLRECT && o->x <= 0 && o->y <= 0 &&
      o->x + o->w >= r->w && o->y + o->h >= r->h) {
    r->nops = 0; r->gen++;
  }
  if (r->nops >= r->capops) {
    r->capops = r->capops ? 2 * r->capops : 256;
    r->ops = (xpp_op *)realloc(r->ops, r->capops * sizeof(xpp_op));
  }
  r->ops[r->nops++] = *o;
  r->serial++; g_dirty++;
}

/* ------------------------------------------------------------------ */
/* fonts                                                               */
/* ------------------------------------------------------------------ */
static int g_font_scale = 100;  /* percent; host may change before load */

XFontStruct *XLoadQueryFont(Display *d, _Xconst char *name)
{
  XFontStruct *fs;
  int w = 7, h = 13, sym = 0, pts = 0;
  unsigned long id;
  const char *p;
  (void)d;
  LOCK();
  if (name) {
    if (sscanf(name, "%dx%d", &w, &h) != 2) {
      w = 7; h = 13;
      if (strstr(name, "symbol")) sym = 1;
      /* XLFD names: pick the pixel or point size field if present */
      p = name; pts = 0;
      {
        int field = 0; const char *q = name;
        for (; *q; q++) {
          if (*q == '-') {
            field++;
            if (field == 7 && isdigit((unsigned char)q[1])) pts = atoi(q + 1);
            if (field == 8 && pts == 0 && isdigit((unsigned char)q[1])) pts = atoi(q + 1) / 10;
          }
        }
      }
      (void)p;
      if (pts > 0) { h = pts + 3; w = (pts * 6) / 10 + 1; }
    }
  }
  w = w * g_font_scale / 100; h = h * g_font_scale / 100;
  if (w < 3) w = 3;
  if (h < 6) h = 6;
  id = new_res(R_FONT);
  fs = (XFontStruct *)calloc(1, sizeof(XFontStruct));
  fs->fid = id;
  fs->ascent = h - h / 4;
  fs->descent = h / 4;
  fs->max_bounds.width = (short)w;
  fs->min_bounds.width = (short)w;
  fs->max_bounds.ascent = (short)fs->ascent;
  fs->max_bounds.descent = (short)fs->descent;
  fs->min_char_or_byte2 = 0;
  fs->max_char_or_byte2 = 255;
  R[id].fs = fs; R[id].fclass = w; R[id].fsize = h; R[id].fsymbol = sym;
  UNLOCK();
  return fs;
}

int XUnloadFont(Display *d, Font f) { (void)d; (void)f; return 1; }

int XTextWidth(XFontStruct *fs, _Xconst char *s, int n)
{
  (void)s;
  return fs ? n * fs->max_bounds.width : n * 7;
}

int XSetFont(Display *d, GC gc, Font f) { (void)d; gc->v.font = f; return 1; }

/* ------------------------------------------------------------------ */
/* display, screen, visual                                             */
/* ------------------------------------------------------------------ */
static Visual g_visual;
static Screen g_screen;
static Display *g_display = NULL;
static int g_scr_w = 1600, g_scr_h = 1000;

XPP_API void xpp_set_screen_size(int w, int h) { g_scr_w = w; g_scr_h = h; }
XPP_API void xpp_set_font_scale(int pct) { g_font_scale = pct; }

Display *XOpenDisplay(_Xconst char *name)
{
  _XPrivDisplay p;
  (void)name;
  if (g_display) return g_display;
  LOCK();
  if (NR == 0) { new_res(R_FREE); /* id 0 unused */ new_res(R_WINDOW); }
  R[ROOT_ID].w = g_scr_w; R[ROOT_ID].h = g_scr_h; R[ROOT_ID].mapped = 1;
  R[ROOT_ID].bg = 0xffffff;
  memset(&g_visual, 0, sizeof(g_visual));
#if defined(__cplusplus) || defined(c_plusplus)
  g_visual.c_class = TrueColor;
#else
  g_visual.class = TrueColor;
#endif
  g_visual.red_mask = 0xff0000; g_visual.green_mask = 0xff00; g_visual.blue_mask = 0xff;
  g_visual.bits_per_rgb = 8; g_visual.map_entries = 256; g_visual.visualid = 1;
  memset(&g_screen, 0, sizeof(g_screen));
  g_screen.root = ROOT_ID;
  g_screen.width = g_scr_w; g_screen.height = g_scr_h;
  g_screen.mwidth = g_scr_w / 4; g_screen.mheight = g_scr_h / 4;
  g_screen.root_depth = 24; g_screen.root_visual = &g_visual;
  g_screen.white_pixel = 0xffffff; g_screen.black_pixel = 0;
  g_screen.cmap = 1; g_screen.ndepths = 1;
  p = (_XPrivDisplay)calloc(1, sizeof(*p));
  p->default_screen = 0; p->nscreens = 1; p->screens = &g_screen;
  p->display_name = (char *)"headless:0";
  p->vendor = (char *)"xppgui";
  g_screen.display = (Display *)p;
  g_display = (Display *)p;
  UNLOCK();
  return g_display;
}

int XCloseDisplay(Display *d) { (void)d; return 0; }
/* nothing here fails the way a real server can, so errors never arise */
XErrorHandler XSetErrorHandler(XErrorHandler h) { (void)h; return NULL; }
int XGetErrorText(Display *d, int code, char *buf, int n) { (void)d; snprintf(buf, n, "error %d", code); return 0; }
int XSync(Display *d, Bool discard) { (void)d; (void)discard; g_dirty++; return 1; }
int XFlush(Display *d) { (void)d; g_dirty++; return 1; }
int XFree(void *p) { free(p); return 1; }
Atom XInternAtom(Display *d, _Xconst char *n, Bool o) { static Atom a = 100; (void)d; (void)n; (void)o; return a++; }
Status XGetIconSizes(Display *d, Window w, XIconSize **l, int *n) { (void)d; (void)w; *l = NULL; *n = 0; return 0; }

int XReadBitmapFileData(_Xconst char *f, unsigned int *w, unsigned int *h,
                        unsigned char **data, int *xh, int *yh)
{ (void)f; (void)w; (void)h; (void)data; (void)xh; (void)yh; return BitmapOpenFailed; }

Bool XkbBell(Display *d, Window w, int pct, Atom name)
{ (void)d; (void)w; (void)pct; (void)name; xpp_host_bell(); return True; }

/* ------------------------------------------------------------------ */
/* colours                                                             */
/* ------------------------------------------------------------------ */
Status XAllocColor(Display *d, Colormap c, XColor *col)
{
  (void)d; (void)c;
  col->pixel = ((unsigned long)(col->red >> 8) << 16) |
               ((unsigned long)(col->green >> 8) << 8) | (col->blue >> 8);
  col->red = (col->pixel >> 16 & 0xff) * 257;
  col->green = (col->pixel >> 8 & 0xff) * 257;
  col->blue = (col->pixel & 0xff) * 257;
  return 1;
}

int XQueryColors(Display *d, Colormap c, XColor *cols, int n)
{
  int i;
  (void)d; (void)c;
  for (i = 0; i < n; i++) {
    unsigned long p = cols[i].pixel;
    cols[i].red = (unsigned short)((p >> 16 & 0xff) * 257);
    cols[i].green = (unsigned short)((p >> 8 & 0xff) * 257);
    cols[i].blue = (unsigned short)((p & 0xff) * 257);
    cols[i].flags = DoRed | DoGreen | DoBlue;
  }
  return 1;
}

int XQueryColor(Display *d, Colormap c, XColor *col) { return XQueryColors(d, c, col, 1); }

static const struct { const char *n; unsigned int rgb; } g_names[] = {
  {"black",0x000000},{"white",0xffffff},{"red",0xff0000},{"green",0x00ff00},
  {"blue",0x0000ff},{"yellow",0xffff00},{"cyan",0x00ffff},{"magenta",0xff00ff},
  {"orange",0xffa500},{"purple",0xa020f0},{"gray",0xbebebe},{"grey",0xbebebe},
  {"brown",0xa52a2a},{"pink",0xffc0cb},{"navy",0x000080},{"darkgreen",0x006400},
  {"lightgray",0xd3d3d3},{"lightgrey",0xd3d3d3},{"darkgray",0xa9a9a9},
  {"violet",0xee82ee},{"gold",0xffd700},{"maroon",0xb03060},{"turquoise",0x40e0d0},
  {NULL,0}};

Status XParseColor(Display *d, Colormap c, _Xconst char *spec, XColor *col)
{
  unsigned int rgb = 0, r, g, b;
  int i, found = 0;
  char low[64];
  (void)d; (void)c;
  if (!spec) return 0;
  if (spec[0] == '#') {
    size_t n = strlen(spec + 1);
    if (n == 6 && sscanf(spec + 1, "%6x", &rgb) == 1) found = 1;
    else if (n == 3 && sscanf(spec + 1, "%3x", &rgb) == 1) {
      rgb = ((rgb >> 8 & 0xf) * 17) << 16 | ((rgb >> 4 & 0xf) * 17) << 8 | (rgb & 0xf) * 17;
      found = 1;
    } else if (n == 12) {
      unsigned int rr, gg, bb;
      if (sscanf(spec + 1, "%4x%4x%4x", &rr, &gg, &bb) == 3) { rgb = (rr >> 8) << 16 | (gg >> 8) << 8 | (bb >> 8); found = 1; }
    }
  } else if (strncmp(spec, "rgb:", 4) == 0 && sscanf(spec + 4, "%x/%x/%x", &r, &g, &b) == 3) {
    if (r > 255) r >>= 8;
    if (g > 255) g >>= 8;
    if (b > 255) b >>= 8;
    rgb = r << 16 | g << 8 | b; found = 1;
  } else {
    for (i = 0; spec[i] && i < 63; i++) low[i] = (char)tolower((unsigned char)spec[i]);
    low[i] = 0;
    for (i = 0; g_names[i].n; i++)
      if (strcmp(low, g_names[i].n) == 0) { rgb = g_names[i].rgb; found = 1; break; }
  }
  if (!found) return 0;
  col->red = (unsigned short)((rgb >> 16 & 0xff) * 257);
  col->green = (unsigned short)((rgb >> 8 & 0xff) * 257);
  col->blue = (unsigned short)((rgb & 0xff) * 257);
  col->pixel = rgb;
  col->flags = DoRed | DoGreen | DoBlue;
  return 1;
}

/* ------------------------------------------------------------------ */
/* GCs                                                                 */
/* ------------------------------------------------------------------ */
GC XCreateGC(Display *d, Drawable dr, unsigned long mask, XGCValues *v)
{
  GC gc = (GC)calloc(1, sizeof(struct _XGC));
  (void)d; (void)dr;
  gc->v.foreground = 0; gc->v.background = 0xffffff;
  gc->v.function = GXcopy; gc->v.line_style = LineSolid;
  if (v) {
    if (mask & GCForeground) gc->v.foreground = v->foreground;
    if (mask & GCBackground) gc->v.background = v->background;
    if (mask & GCFunction) gc->v.function = v->function;
    if (mask & GCLineWidth) gc->v.line_width = v->line_width;
    if (mask & GCLineStyle) gc->v.line_style = v->line_style;
    if (mask & GCFont) gc->v.font = v->font;
  }
  return gc;
}
Status XGetGCValues(Display *d, GC gc, unsigned long mask, XGCValues *v)
{
  (void)d;
  if (mask & GCForeground) v->foreground = gc->v.foreground;
  if (mask & GCBackground) v->background = gc->v.background;
  if (mask & GCFunction) v->function = gc->v.function;
  if (mask & GCLineWidth) v->line_width = gc->v.line_width;
  if (mask & GCLineStyle) v->line_style = gc->v.line_style;
  if (mask & GCFont) v->font = gc->v.font;
  return 1;
}
int XFreeGC(Display *d, GC gc) { (void)d; free(gc); return 1; }
int XSetForeground(Display *d, GC gc, unsigned long p) { (void)d; gc->v.foreground = p; return 1; }
int XSetBackground(Display *d, GC gc, unsigned long p) { (void)d; gc->v.background = p; return 1; }
int XSetFunction(Display *d, GC gc, int f) { (void)d; gc->v.function = f; return 1; }
int XSetFillStyle(Display *d, GC gc, int f) { (void)d; gc->v.fill_style = f; return 1; }
int XSetLineAttributes(Display *d, GC gc, unsigned int w, int ls, int cs, int js)
{ (void)d; gc->v.line_width = (int)w; gc->v.line_style = ls; gc->v.cap_style = cs; gc->v.join_style = js; return 1; }
int XSetDashes(Display *d, GC gc, int off, _Xconst char *dl, int n)
{
  (void)d; (void)off;
  if (n > 16) n = 16;
  memcpy(gc->dashes, dl, n); gc->ndash = n;
  return 1;
}

/* ------------------------------------------------------------------ */
/* windows                                                             */
/* ------------------------------------------------------------------ */
Window XCreateSimpleWindow(Display *d, Window parent, int x, int y,
                           unsigned int w, unsigned int h, unsigned int bw,
                           unsigned long border, unsigned long bg)
{
  unsigned long id;
  (void)d;
  LOCK();
  id = new_res(R_WINDOW);
  R[id].parent = parent ? parent : ROOT_ID;
  R[id].x = x; R[id].y = y; R[id].w = (int)w; R[id].h = (int)h;
  R[id].bw = (int)bw; R[id].border = border; R[id].bg = bg;
  R[id].stack = ++g_stack; R[id].depth = 24;
  g_dirty++;
  UNLOCK();
  return id;
}

static void push_internal_expose(Window w);

static void map_one(Window w, int recurse, int expose)
{
  int i;
  Res *r = res(w);
  if (!r || r->kind != R_WINDOW) return;
  r->mapped = 1;
  r->serial++;
  if (expose) push_internal_expose(w);
  if (recurse)
    for (i = 0; i < NR; i++)
      if (R[i].kind == R_WINDOW && R[i].alive && R[i].parent == w) map_one(i, 1, expose);
}

int XMapWindow(Display *d, Window w)
{ (void)d; LOCK(); map_one(w, 0, 1); g_dirty++; UNLOCK(); return 1; }
int XMapRaised(Display *d, Window w)
{ (void)d; LOCK(); if (res(w)) R[w].stack = ++g_stack; map_one(w, 0, 1); g_dirty++; UNLOCK(); return 1; }
int XMapSubwindows(Display *d, Window w)
{
  int i;
  (void)d;
  LOCK();
  for (i = 0; i < NR; i++)
    if (R[i].kind == R_WINDOW && R[i].alive && R[i].parent == w) map_one(i, 0, 1);
  g_dirty++;
  UNLOCK();
  return 1;
}
int XUnmapWindow(Display *d, Window w)
{ (void)d; LOCK(); if (res(w)) { R[w].mapped = 0; R[w].serial++; } g_dirty++; UNLOCK(); return 1; }
int XIconifyWindow(Display *d, Window w, int s)
{ (void)d; (void)s; LOCK(); if (res(w)) { R[w].mapped = 0; R[w].serial++; } g_dirty++; UNLOCK(); return 1; }
int XRaiseWindow(Display *d, Window w)
{ (void)d; LOCK(); if (res(w)) R[w].stack = ++g_stack; g_dirty++; UNLOCK(); return 1; }
int XLowerWindow(Display *d, Window w)
{ (void)d; LOCK(); if (res(w)) R[w].stack = -(++g_stack); g_dirty++; UNLOCK(); return 1; }

static void destroy_tree(Window w)
{
  int i;
  for (i = 0; i < NR; i++)
    if (R[i].kind == R_WINDOW && R[i].alive && R[i].parent == w && (Window)i != w)
      destroy_tree(i);
  if (res(w) && w != ROOT_ID) {
    R[w].alive = 0; R[w].mapped = 0;
    free_lists(&R[w]);
    R[w].kind = R_FREE;
    if (g_focus == w) g_focus = 0;
  }
}

int XDestroyWindow(Display *d, Window w)
{ (void)d; LOCK(); destroy_tree(w); g_dirty++; UNLOCK(); xpp_host_window_gone(w); return 1; }
int XDestroySubwindows(Display *d, Window w)
{
  int i;
  (void)d;
  LOCK();
  for (i = 0; i < NR; i++)
    if (R[i].kind == R_WINDOW && R[i].alive && R[i].parent == w && (Window)i != w) destroy_tree(i);
  g_dirty++;
  UNLOCK();
  return 1;
}

/* as on a real server: a window whose size changes loses its contents
   and gets an Expose, which is when XPP redraws it */
static void resize_res(Window w, int x, int y, int wd, int ht)
{
  Res *r = &R[w];
  int changed = (r->w != wd || r->h != ht);
  r->x = x; r->y = y; r->w = wd; r->h = ht; r->serial++;
  if (changed && r->kind == R_WINDOW) {
    list_clear(r);
    if (r->mapped) push_internal_expose(w);
  }
}

int XResizeWindow(Display *d, Window w, unsigned int wd, unsigned int ht)
{
  (void)d; LOCK();
  if (res(w)) resize_res(w, R[w].x, R[w].y, (int)wd, (int)ht);
  g_dirty++; UNLOCK(); return 1;
}
int XMoveWindow(Display *d, Window w, int x, int y)
{ (void)d; LOCK(); if (res(w)) resize_res(w, x, y, R[w].w, R[w].h); g_dirty++; UNLOCK(); return 1; }
int XMoveResizeWindow(Display *d, Window w, int x, int y, unsigned int wd, unsigned int ht)
{
  (void)d; LOCK();
  if (res(w)) resize_res(w, x, y, (int)wd, (int)ht);
  g_dirty++; UNLOCK(); return 1;
}
int XSelectInput(Display *d, Window w, long m) { (void)d; LOCK(); if (res(w)) R[w].mask = m; UNLOCK(); return 1; }
int XSetWindowBackground(Display *d, Window w, unsigned long p)
{ (void)d; LOCK(); if (res(w)) { R[w].bg = p; R[w].serial++; } g_dirty++; UNLOCK(); return 1; }
int XSetWindowBackgroundPixmap(Display *d, Window w, Pixmap p) { (void)d; (void)w; (void)p; return 1; }
int XSetWindowBorder(Display *d, Window w, unsigned long p) { (void)d; LOCK(); if (res(w)) R[w].border = p; UNLOCK(); return 1; }
int XSetWindowBorderWidth(Display *d, Window w, unsigned int bw)
{ (void)d; LOCK(); if (res(w)) { R[w].bw = (int)bw; R[w].serial++; } g_dirty++; UNLOCK(); return 1; }
int XDefineCursor(Display *d, Window w, Cursor c)
{ (void)d; LOCK(); if (res(w) && res(c)) R[w].cursor = R[c].fclass; UNLOCK(); return 1; }
Cursor XCreateFontCursor(Display *d, unsigned int shape)
{ unsigned long id; (void)d; LOCK(); id = new_res(R_CURSOR); R[id].fclass = (int)shape; UNLOCK(); return id; }

static void set_title(Window w, const char *s)
{
  LOCK();
  if (res(w) && s) { strncpy(R[w].title, s, 127); R[w].title[127] = 0; R[w].serial++; }
  g_dirty++;
  UNLOCK();
}

Status XStringListToTextProperty(char **list, int n, XTextProperty *tp)
{
  size_t len = 0; int i; char *v;
  for (i = 0; i < n; i++) len += strlen(list[i]) + 1;
  v = (char *)calloc(1, len + 1);
  for (i = 0; i < n; i++) { strcat(v, list[i]); if (i < n - 1) strcat(v, " "); }
  tp->value = (unsigned char *)v; tp->encoding = 31; tp->format = 8; tp->nitems = strlen(v);
  return 1;
}
void XSetWMName(Display *d, Window w, XTextProperty *tp) { (void)d; if (tp) set_title(w, (const char *)tp->value); }
void XSetWMProperties(Display *d, Window w, XTextProperty *wn, XTextProperty *in, char **argv,
                      int argc, XSizeHints *nh, XWMHints *wh, XClassHint *ch)
{ (void)d; (void)in; (void)argv; (void)argc; (void)nh; (void)wh; (void)ch; if (wn) set_title(w, (const char *)wn->value); }
int XStoreName(Display *d, Window w, _Xconst char *s) { (void)d; set_title(w, s); return 1; }
/* the GUI decides window sizes, so size hints are not kept */
Status XGetWMNormalHints(Display *d, Window w, XSizeHints *h, long *supplied)
{ (void)d; (void)w; memset(h, 0, sizeof(*h)); if (supplied) *supplied = 0; return 0; }
void XSetWMNormalHints(Display *d, Window w, XSizeHints *h) { (void)d; (void)w; (void)h; }
Status XSetWMProtocols(Display *d, Window w, Atom *p, int n) { (void)d; (void)w; (void)p; (void)n; return 1; }

Status XGetGeometry(Display *d, Drawable dr, Window *root, int *x, int *y,
                    unsigned int *w, unsigned int *h, unsigned int *bw, unsigned int *depth)
{
  Res *r;
  (void)d;
  LOCK();
  r = res(dr);
  *root = ROOT_ID;
  if (!r) { *x = *y = 0; *w = *h = 1; *bw = 0; *depth = 24; UNLOCK(); return 0; }
  *x = r->x; *y = r->y; *w = (unsigned int)r->w; *h = (unsigned int)r->h;
  *bw = (unsigned int)r->bw; *depth = (unsigned int)(r->depth ? r->depth : 24);
  UNLOCK();
  return 1;
}

Status XGetWindowAttributes(Display *d, Window w, XWindowAttributes *a)
{
  Res *r;
  (void)d;
  memset(a, 0, sizeof(*a));
  LOCK();
  r = res(w);
  a->visual = &g_visual; a->colormap = 1; a->depth = 24; a->root = ROOT_ID;
  a->screen = &g_screen; a->class = InputOutput;
  if (r) {
    a->x = r->x; a->y = r->y; a->width = r->w; a->height = r->h;
    a->border_width = r->bw; a->map_state = r->mapped ? IsViewable : IsUnmapped;
    a->your_event_mask = r->mask;
  }
  UNLOCK();
  return 1;
}

int XSetInputFocus(Display *d, Window w, int rt, Time t) { (void)d; (void)rt; (void)t; g_focus = w; return 1; }
int XGetInputFocus(Display *d, Window *w, int *rt) { (void)d; *w = g_focus; *rt = RevertToParent; return 1; }

/* ------------------------------------------------------------------ */
/* pixmaps                                                             */
/* ------------------------------------------------------------------ */
Pixmap XCreatePixmap(Display *d, Drawable dr, unsigned int w, unsigned int h, unsigned int depth)
{
  unsigned long id;
  (void)d; (void)dr;
  LOCK();
  id = new_res(R_PIXMAP);
  R[id].w = (int)w; R[id].h = (int)h; R[id].depth = (int)depth; R[id].bg = 0xffffff;
  UNLOCK();
  return id;
}
Pixmap XCreateBitmapFromData(Display *d, Drawable dr, _Xconst char *data, unsigned int w, unsigned int h)
{ (void)data; return XCreatePixmap(d, dr, w, h, 1); }
Pixmap XCreatePixmapFromBitmapData(Display *d, Drawable dr, char *data, unsigned int w, unsigned int h,
                                   unsigned long fg, unsigned long bg, unsigned int depth)
{ (void)data; (void)fg; (void)bg; return XCreatePixmap(d, dr, w, h, depth); }
int XFreePixmap(Display *d, Pixmap p)
{ (void)d; LOCK(); if (res(p) && R[p].kind == R_PIXMAP) { free_lists(&R[p]); R[p].kind = R_FREE; } UNLOCK(); return 1; }

/* ------------------------------------------------------------------ */
/* drawing                                                             */
/* ------------------------------------------------------------------ */
int XClearWindow(Display *d, Window w)
{ (void)d; LOCK(); if (res(w)) list_clear(&R[w]); UNLOCK(); return 1; }

int XClearArea(Display *d, Window w, int x, int y, unsigned int wd, unsigned int ht, Bool ex)
{
  Res *r;
  (void)d;
  LOCK();
  r = res(w);
  if (r) {
    int ww = wd ? (int)wd : r->w - x, hh = ht ? (int)ht : r->h - y;
    list_clear_area(r, x, y, ww, hh);
  }
  UNLOCK();
  if (ex) { LOCK(); push_internal_expose(w); UNLOCK(); }
  return 1;
}

int XDrawLine(Display *d, Drawable dr, GC gc, int x1, int y1, int x2, int y2)
{
  xpp_op o; (void)d;
  memset(&o, 0, sizeof o);
  o.type = XOP_LINE; o.x = x1; o.y = y1; o.x2 = x2; o.y2 = y2;
  LOCK(); add_op(dr, gc, &o); UNLOCK();
  return 1;
}
int XDrawPoint(Display *d, Drawable dr, GC gc, int x, int y)
{
  xpp_op o; (void)d;
  memset(&o, 0, sizeof o);
  o.type = XOP_POINT; o.x = x; o.y = y;
  LOCK(); add_op(dr, gc, &o); UNLOCK();
  return 1;
}
int XDrawRectangle(Display *d, Drawable dr, GC gc, int x, int y, unsigned int w, unsigned int h)
{
  xpp_op o; (void)d;
  memset(&o, 0, sizeof o);
  o.type = XOP_RECT; o.x = x; o.y = y; o.w = (int)w; o.h = (int)h;
  LOCK(); add_op(dr, gc, &o); UNLOCK();
  return 1;
}
int XFillRectangle(Display *d, Drawable dr, GC gc, int x, int y, unsigned int w, unsigned int h)
{
  xpp_op o; (void)d;
  memset(&o, 0, sizeof o);
  o.type = XOP_FILLRECT; o.x = x; o.y = y; o.w = (int)w; o.h = (int)h;
  LOCK(); add_op(dr, gc, &o); UNLOCK();
  return 1;
}
int XDrawArc(Display *d, Drawable dr, GC gc, int x, int y, unsigned int w, unsigned int h, int a1, int a2)
{
  xpp_op o; (void)d;
  memset(&o, 0, sizeof o);
  o.type = XOP_ARC; o.x = x; o.y = y; o.w = (int)w; o.h = (int)h; o.a1 = a1; o.a2 = a2;
  LOCK(); add_op(dr, gc, &o); UNLOCK();
  return 1;
}
int XFillArc(Display *d, Drawable dr, GC gc, int x, int y, unsigned int w, unsigned int h, int a1, int a2)
{
  xpp_op o; (void)d;
  memset(&o, 0, sizeof o);
  o.type = XOP_FILLARC; o.x = x; o.y = y; o.w = (int)w; o.h = (int)h; o.a1 = a1; o.a2 = a2;
  LOCK(); add_op(dr, gc, &o); UNLOCK();
  return 1;
}
int XDrawString(Display *d, Drawable dr, GC gc, int x, int y, _Xconst char *s, int n)
{
  xpp_op o; Res *r, *f; (void)d;
  if (n <= 0 || !s) return 1;
  memset(&o, 0, sizeof o);
  o.type = XOP_TEXT; o.x = x; o.y = y;
  LOCK();
  r = res(dr);
  if (r) {
    f = gc ? res(gc->v.font) : NULL;
    o.w = n * (f && f->kind == R_FONT ? f->fclass : 7);
    o.h = f && f->kind == R_FONT ? f->fsize : 13;
    o.text = store_text(r, s, n);
    o.tlen = n;
    add_op(dr, gc, &o);
  }
  UNLOCK();
  return 1;
}

int XDrawLines(Display *d, Drawable dr, GC gc, XPoint *p, int n, int mode)
{
  int i, x, y;
  if (n < 1) return 1;
  x = p[0].x; y = p[0].y;
  for (i = 1; i < n; i++) {
    int x2 = p[i].x, y2 = p[i].y;
    if (mode == CoordModePrevious) { x2 += x; y2 += y; }
    XDrawLine(d, dr, gc, x, y, x2, y2);
    x = x2; y = y2;
  }
  return 1;
}
int XDrawSegments(Display *d, Drawable dr, GC gc, XSegment *s, int n)
{
  int i;
  for (i = 0; i < n; i++) XDrawLine(d, dr, gc, s[i].x1, s[i].y1, s[i].x2, s[i].y2);
  return 1;
}
int XFillPolygon(Display *d, Drawable dr, GC gc, XPoint *p, int n, int shape, int mode)
{
  xpp_op o; Res *r;
  int *c, i, x = 0, y = 0, x1, y1;
  (void)d; (void)shape;
  if (n < 3) return 1;
  c = (int *)malloc(2 * n * sizeof(int));
  if (!c) return 0;
  memset(&o, 0, sizeof o);
  for (i = 0; i < n; i++) {
    if (mode == CoordModePrevious && i > 0) { x += p[i].x; y += p[i].y; }
    else { x = p[i].x; y = p[i].y; }
    c[2 * i] = x; c[2 * i + 1] = y;
  }
  o.x = x1 = c[0]; o.y = y1 = c[1];
  for (i = 1; i < n; i++) {
    if (c[2 * i] < o.x) o.x = c[2 * i];
    if (c[2 * i] > x1) x1 = c[2 * i];
    if (c[2 * i + 1] < o.y) o.y = c[2 * i + 1];
    if (c[2 * i + 1] > y1) y1 = c[2 * i + 1];
  }
  for (i = 0; i < n; i++) { c[2 * i] -= o.x; c[2 * i + 1] -= o.y; }
  o.type = XOP_FILLPOLY; o.w = x1 - o.x; o.h = y1 - o.y;
  LOCK();
  r = res(dr);
  if (r) {
    o.tlen = 2 * n * (int)sizeof(int);
    o.text = store_text(r, (const char *)c, o.tlen);
    add_op(dr, gc, &o);
  }
  UNLOCK();
  free(c);
  return 1;
}

int XCopyArea(Display *d, Drawable src, Drawable dst, GC gc, int sx, int sy,
              unsigned int w, unsigned int h, int dx, int dy)
{
  Res *s, *t;
  int i, a, b, c, e, n;
  (void)d;
  LOCK();
  s = res(src); t = res(dst);
  if (s && t && s != t) {
    list_clear_area(t, dx, dy, (int)w, (int)h);
    n = s->nops;
    for (i = 0; i < n; i++) {
      xpp_op o = s->ops[i];
      bbox(&o, &a, &b, &c, &e);
      if (c < sx || a > sx + (int)w || e < sy || b > sy + (int)h) continue;
      o.x += dx - sx; o.y += dy - sy;
      if (o.type == XOP_LINE) { o.x2 += dx - sx; o.y2 += dy - sy; }
      if (o.type == XOP_TEXT || o.type == XOP_FILLPOLY) o.text = store_text(t, s->txt + s->ops[i].text, o.tlen);
      if (t->nops >= t->capops) {
        t->capops = t->capops ? 2 * t->capops : 256;
        t->ops = (xpp_op *)realloc(t->ops, t->capops * sizeof(xpp_op));
      }
      t->ops[t->nops++] = o;
    }
    t->serial++; g_dirty++;
  }
  (void)gc;
  UNLOCK();
  return 1;
}

/* ------------------------------------------------------------------ */
/* software rasteriser for XGetImage                                   */
/* ------------------------------------------------------------------ */
typedef struct { unsigned int *px; int w, h; } Canvas;

static void cput(Canvas *c, int x, int y, unsigned int col)
{ if (x >= 0 && y >= 0 && x < c->w && y < c->h) c->px[y * c->w + x] = col; }

static void cline(Canvas *c, int x0, int y0, int x1, int y1, unsigned int col)
{
  int dx = abs(x1 - x0), sx = x0 < x1 ? 1 : -1, dy = -abs(y1 - y0), sy = y0 < y1 ? 1 : -1;
  int err = dx + dy, e2, guard = 0;
  for (;;) {
    cput(c, x0, y0, col);
    if ((x0 == x1 && y0 == y1) || ++guard > 100000) break;
    e2 = 2 * err;
    if (e2 >= dy) { err += dy; x0 += sx; }
    if (e2 <= dx) { err += dx; y0 += sy; }
  }
}

/* fill a polygon by scan lines (even-odd rule) */
static void cpoly(Canvas *c, const int *p, int n, int ox, int oy, int h, unsigned int col)
{
  int yy, i, j, k, m, xs[64];
  for (yy = 0; yy <= h; yy++) {
    m = 0;
    for (i = 0, j = n - 1; i < n; j = i++) {
      int y0 = p[2 * j + 1], y1 = p[2 * i + 1];
      if ((y0 <= yy) == (y1 <= yy) || m >= 64) continue;
      xs[m++] = p[2 * j] + (int)((double)(yy - y0) * (p[2 * i] - p[2 * j]) / (y1 - y0));
    }
    for (i = 1; i < m; i++)
      for (k = xs[i], j = i; j > 0 && xs[j - 1] > k; j--) { xs[j] = xs[j - 1]; xs[j - 1] = k; }
    for (i = 0; i + 1 < m; i += 2)
      for (k = xs[i]; k <= xs[i + 1]; k++) cput(c, k + ox, yy + oy, col);
  }
}

static void raster_list(Canvas *c, Res *r, int ox, int oy)
{
  int i, k, xx, yy;
  for (i = 0; i < r->nops; i++) {
    xpp_op *o = &r->ops[i];
    unsigned int col = o->fg;
    switch (o->type) {
    case XOP_LINE: cline(c, o->x + ox, o->y + oy, o->x2 + ox, o->y2 + oy, col); break;
    case XOP_POINT: cput(c, o->x + ox, o->y + oy, col); break;
    case XOP_RECT:
      cline(c, o->x + ox, o->y + oy, o->x + o->w + ox, o->y + oy, col);
      cline(c, o->x + o->w + ox, o->y + oy, o->x + o->w + ox, o->y + o->h + oy, col);
      cline(c, o->x + o->w + ox, o->y + o->h + oy, o->x + ox, o->y + o->h + oy, col);
      cline(c, o->x + ox, o->y + o->h + oy, o->x + ox, o->y + oy, col);
      break;
    case XOP_FILLRECT:
      for (yy = o->y; yy < o->y + o->h; yy++)
        for (xx = o->x; xx < o->x + o->w; xx++) cput(c, xx + ox, yy + oy, col);
      break;
    case XOP_ARC: case XOP_FILLARC: {
      double cx = o->x + o->w / 2.0 + ox, cy = o->y + o->h / 2.0 + oy;
      double rx = o->w / 2.0, ry = o->h / 2.0;
      if (o->type == XOP_FILLARC) {
        for (yy = (int)(cy - ry); yy <= (int)(cy + ry); yy++)
          for (xx = (int)(cx - rx); xx <= (int)(cx + rx); xx++) {
            double u = rx > 0 ? (xx - cx) / rx : 0, v = ry > 0 ? (yy - cy) / ry : 0;
            if (u * u + v * v <= 1.0) cput(c, xx, yy, col);
          }
      } else {
        int px = (int)(cx + rx), py = (int)cy;
        for (k = 1; k <= 64; k++) {
          double t = 2 * 3.14159265358979 * k / 64.0;
          int nx = (int)(cx + rx * cos(t)), ny = (int)(cy - ry * sin(t));
          cline(c, px, py, nx, ny, col); px = nx; py = ny;
        }
      }
      break; }
    case XOP_FILLPOLY: {
      int *p = (int *)malloc(o->tlen);
      if (!p) break;
      memcpy(p, r->txt + o->text, o->tlen);   /* the pool is not aligned */
      cpoly(c, p, o->tlen / (2 * (int)sizeof(int)), o->x + ox, o->y + oy, o->h, col);
      free(p);
      break; }
    case XOP_TEXT:
      /* glyphs are not rasterised; mark each character cell's baseline */
      for (k = 0; k < o->tlen; k++)
        if (r->txt[o->text + k] != ' ')
          cline(c, o->x + ox + k * (o->w / (o->tlen ? o->tlen : 1)), o->y + oy - 1,
                o->x + ox + (k + 1) * (o->w / (o->tlen ? o->tlen : 1)) - 2, o->y + oy - 1, col);
      break;
    }
  }
}

static void raster_tree(Canvas *c, Window w, int ox, int oy)
{
  int i;
  Res *r = res(w);
  if (!r) return;
  raster_list(c, r, ox, oy);
  if (r->kind != R_WINDOW) return;
  for (i = 0; i < NR; i++)
    if (R[i].kind == R_WINDOW && R[i].alive && R[i].mapped && R[i].parent == w && (Window)i != w) {
      int xx, yy;
      for (yy = 0; yy < R[i].h; yy++)
        for (xx = 0; xx < R[i].w; xx++) cput(c, ox + R[i].x + xx, oy + R[i].y + yy, (unsigned int)R[i].bg);
      raster_tree(c, i, ox + R[i].x, oy + R[i].y);
    }
}

static unsigned long img_get(XImage *im, int x, int y)
{
  if (x < 0 || y < 0 || x >= im->width || y >= im->height) return 0;
  return ((unsigned int *)im->data)[y * im->width + x];
}
static int img_put(XImage *im, int x, int y, unsigned long p)
{
  if (x < 0 || y < 0 || x >= im->width || y >= im->height) return 0;
  ((unsigned int *)im->data)[y * im->width + x] = (unsigned int)p;
  return 1;
}
static int img_destroy(XImage *im) { free(im->data); free(im); return 1; }

XImage *XGetImage(Display *d, Drawable dr, int x, int y, unsigned int w, unsigned int h,
                  unsigned long planes, int fmt)
{
  XImage *im;
  Canvas c;
  int i;
  Res *r;
  (void)d; (void)planes; (void)fmt;
  im = (XImage *)calloc(1, sizeof(XImage));
  im->width = (int)w; im->height = (int)h; im->format = ZPixmap; im->depth = 24;
  im->bits_per_pixel = 32; im->bytes_per_line = (int)w * 4;
  im->red_mask = 0xff0000; im->green_mask = 0xff00; im->blue_mask = 0xff;
  im->data = (char *)calloc(w * h + 1, 4);
  im->f.get_pixel = img_get; im->f.put_pixel = img_put; im->f.destroy_image = img_destroy;
  c.px = (unsigned int *)im->data; c.w = (int)w; c.h = (int)h;
  LOCK();
  r = res(dr);
  if (r) {
    for (i = 0; i < (int)(w * h); i++) c.px[i] = (unsigned int)r->bg;
    raster_tree(&c, dr, -x, -y);
  }
  UNLOCK();
  return im;
}

/* ------------------------------------------------------------------ */
/* keyboard                                                            */
/* ------------------------------------------------------------------ */
/* The GUI sends key events with the keysym itself in xkey.keycode.  XPP's
   scripts make their own events, through XKeysymToKeycode, whose result has
   only 8 bits: ASCII stands for itself, and the other keys XPP knows are
   128 + their place in this table. */
static const KeySym g_special[] = {
  XK_Return, XK_Escape, XK_BackSpace, XK_Tab, XK_Delete, XK_Home, XK_End,
  XK_Left, XK_Right, XK_Up, XK_Down, XK_Page_Up, XK_Page_Down, XK_KP_Enter, XK_Linefeed };
#define NSPECIAL (sizeof g_special / sizeof g_special[0])

KeyCode XKeysymToKeycode(Display *d, KeySym ks)
{
  size_t i;
  (void)d;
  if (ks >= 0x20 && ks < 0x7f) return (KeyCode)ks;
  for (i = 0; i < NSPECIAL; i++) if (g_special[i] == ks) return (KeyCode)(128 + i);
  return 0;
}

static KeySym event_keysym(const XKeyEvent *ev)
{
  if (ev->keycode >= 128 && ev->keycode < 128 + NSPECIAL) return g_special[ev->keycode - 128];
  return (KeySym)ev->keycode;
}

KeySym XLookupKeysym(XKeyEvent *ev, int index) { (void)index; return event_keysym(ev); }
char *XKeysymToString(KeySym k)
{
  static char s[24];
  if (k > 0x20 && k < 0x7f) snprintf(s, sizeof s, "%c", (int)k);
  else snprintf(s, sizeof s, "0x%lx", (unsigned long)k);
  return s;
}

int XLookupString(XKeyEvent *ev, char *buf, int n, KeySym *ks, XComposeStatus *st)
{
  KeySym k = event_keysym(ev);
  int c = -1;
  (void)st;
  if (ks) *ks = k;
  if (k >= 0x20 && k < 0x7f) {
    c = (int)k;
    if (ev->state & ControlMask) c &= 0x1f;
  } else switch (k) {
    case XK_Return: case XK_KP_Enter: c = 13; break;
    case XK_Escape: c = 27; break;
    case XK_BackSpace: c = 8; break;
    case XK_Tab: c = 9; break;
    case XK_Delete: c = 127; break;
    default: c = -1;
  }
  if (c < 0 || n < 1) return 0;
  buf[0] = (char)c;
  if (n > 1) buf[1] = 0;
  return 1;
}

/* ------------------------------------------------------------------ */
/* events                                                              */
/* ------------------------------------------------------------------ */
#define QMAX 4096
static XEvent g_q[QMAX];
static int g_qh = 0, g_qt = 0;

static int q_len(void) { return (g_qt - g_qh + QMAX) % QMAX; }
static void q_push(XEvent *e)
{
  if (q_len() >= QMAX - 1) return;
  g_q[g_qt] = *e;
  g_qt = (g_qt + 1) % QMAX;
}

static void push_internal_expose(Window w)
{
  XEvent e;
  Res *r = res(w);
  memset(&e, 0, sizeof e);
  e.type = Expose;
  e.xexpose.window = w; e.xexpose.display = g_display;
  e.xexpose.width = r ? r->w : 0; e.xexpose.height = r ? r->h : 0;
  q_push(&e);
}

int xpp_in_main_loop = 0;

int XPending(Display *d)
{
  int n;
  (void)d;
  LOCK(); n = q_len(); UNLOCK();
  return n;
}

int XNextEvent(Display *d, XEvent *ev)
{
  (void)d;
  for (;;) {
    LOCK();
    if (q_len() > 0) {
      *ev = g_q[g_qh];
      g_qh = (g_qh + 1) % QMAX;
      UNLOCK();
      return 0;
    }
    UNLOCK();
    if (!xpp_host_wait(xpp_in_main_loop)) nap_ms(5);
  }
}

/* peek: returns 1 and copies the head event without removing it */
int xpp_peek_event(XEvent *ev)
{
  int ok = 0;
  LOCK();
  if (q_len() > 0) { *ev = g_q[g_qh]; ok = 1; }
  UNLOCK();
  return ok;
}

Status XSendEvent(Display *d, Window w, Bool prop, long mask, XEvent *ev)
{
  (void)d; (void)prop; (void)mask;
  LOCK();
  ev->xany.window = w;
  ev->xany.send_event = True;
  q_push(ev);
  UNLOCK();
  return 1;
}

/* ------------------------------------------------------------------ */
/* API for the GUI thread                                              */
/* ------------------------------------------------------------------ */
XPP_API unsigned int xpp_dirty(void) { return g_dirty; }

XPP_API int xpp_nres(void) { return NR; }

XPP_API int xpp_window_info(unsigned long id, xpp_winfo *out)
{
  Res *r;
  int ok = 0;
  LOCK();
  r = res(id);
  memset(out, 0, sizeof(*out));
  if (r && (r->kind == R_WINDOW || r->kind == R_PIXMAP)) {
    out->id = id; out->parent = r->parent; out->kind = r->kind;
    out->x = r->x; out->y = r->y; out->w = r->w; out->h = r->h; out->bw = r->bw;
    out->bg = (unsigned int)(r->bg & 0xffffff); out->border = (unsigned int)(r->border & 0xffffff);
    out->mapped = r->mapped; out->stack = r->stack; out->mask = r->mask;
    out->cursor = r->cursor; out->nops = r->nops; out->nxops = r->nxops;
    out->ntxt = r->ntxt; out->gen = r->gen; out->serial = r->serial;
    memcpy(out->title, r->title, sizeof(out->title));
    ok = 1;
  }
  UNLOCK();
  return ok;
}

/* list of live windows whose parent is `parent` (0 = all windows) */
XPP_API int xpp_children(unsigned long parent, unsigned long *buf, int max)
{
  int i, n = 0;
  LOCK();
  for (i = 2; i < NR && n < max; i++)
    if (R[i].kind == R_WINDOW && R[i].alive && (parent == 0 || R[i].parent == parent))
      buf[n++] = (unsigned long)i;
  UNLOCK();
  return n;
}

/* copy ops[start..] (or the xor overlay) and the text pool.  Returns the
   number of ops copied; *gen receives the list generation so the caller
   knows whether its cached prefix is still valid. */
XPP_API int xpp_get_ops(unsigned long id, int xorlist, int start, xpp_op *buf, int max,
                        char *txt, int txtmax, unsigned int *gen)
{
  Res *r;
  int n = 0, i;
  LOCK();
  r = res(id);
  if (r) {
    xpp_op *src = xorlist ? r->xops : r->ops;
    int cnt = xorlist ? r->nxops : r->nops;
    if (gen) *gen = r->gen;
    for (i = start; i < cnt && n < max; i++) buf[n++] = src[i];
    if (txt && txtmax > 0) {
      int m = r->ntxt < txtmax ? r->ntxt : txtmax;
      memcpy(txt, r->txt, m);
    }
  }
  UNLOCK();
  return n;
}

XPP_API int xpp_font_info(unsigned long fid, int *w, int *h, int *ascent, int *sym)
{
  Res *r;
  int ok = 0;
  LOCK();
  r = res(fid);
  if (r && r->kind == R_FONT) {
    *w = r->fclass; *h = r->fsize; *ascent = r->fs->ascent; *sym = r->fsymbol; ok = 1;
  }
  UNLOCK();
  return ok;
}

static void fill_common(XEvent *e, int type, unsigned long w)
{
  memset(e, 0, sizeof(*e));
  e->type = type;
  e->xany.window = w;
  e->xany.display = g_display;
}

XPP_API void xpp_push_key(unsigned long w, unsigned long keysym, unsigned int state)
{
  XEvent e;
  fill_common(&e, KeyPress, w);
  e.xkey.keycode = (unsigned int)keysym;
  e.xkey.state = state;
  e.xkey.root = ROOT_ID;
  LOCK(); q_push(&e); UNLOCK();
  xpp_host_wake();
}

XPP_API void xpp_push_button(unsigned long w, int press, int x, int y, int button, unsigned int state)
{
  XEvent e;
  fill_common(&e, press ? ButtonPress : ButtonRelease, w);
  e.xbutton.x = x; e.xbutton.y = y; e.xbutton.button = (unsigned int)button;
  e.xbutton.state = state; e.xbutton.root = ROOT_ID; e.xbutton.same_screen = True;
  LOCK(); q_push(&e); UNLOCK();
  xpp_host_wake();
}

XPP_API void xpp_push_motion(unsigned long w, int x, int y, unsigned int state)
{
  XEvent e;
  fill_common(&e, MotionNotify, w);
  e.xmotion.x = x; e.xmotion.y = y; e.xmotion.state = state; e.xmotion.root = ROOT_ID;
  LOCK();
  /* collapse consecutive motion events */
  if (q_len() > 0) {
    int last = (g_qt - 1 + QMAX) % QMAX;
    if (g_q[last].type == MotionNotify && g_q[last].xany.window == w) { g_q[last] = e; UNLOCK(); xpp_host_wake(); return; }
  }
  q_push(&e);
  UNLOCK();
  xpp_host_wake();
}

XPP_API void xpp_push_crossing(unsigned long w, int enter)
{
  XEvent e;
  fill_common(&e, enter ? EnterNotify : LeaveNotify, w);
  e.xcrossing.root = ROOT_ID;
  LOCK(); q_push(&e); UNLOCK();
  xpp_host_wake();
}

XPP_API void xpp_push_configure(unsigned long w, int width, int height)
{
  XEvent e;
  fill_common(&e, ConfigureNotify, w);
  e.xconfigure.window = w; e.xconfigure.width = width; e.xconfigure.height = height;
  LOCK();
  if (res(w)) { R[w].w = width; R[w].h = height; }
  q_push(&e);
  UNLOCK();
  xpp_host_wake();
}

XPP_API void xpp_push_expose(unsigned long w)
{ LOCK(); push_internal_expose(w); UNLOCK(); xpp_host_wake(); }

XPP_API int xpp_queue_length(void) { return XPending(NULL); }

/* drop everything still queued (used after a dialog is cancelled) */
XPP_API void xpp_flush_queue(void) { LOCK(); g_qh = g_qt = 0; UNLOCK(); }

/* a key sequence, queued atomically so XPP sees it as typed-ahead */
XPP_API void xpp_push_keys(unsigned long w, const unsigned long *keysyms, int n)
{
  XEvent e;
  int i;
  LOCK();
  for (i = 0; i < n; i++) {
    fill_common(&e, KeyPress, w);
    e.xkey.keycode = (unsigned int)keysyms[i];
    e.xkey.root = ROOT_ID;
    q_push(&e);
  }
  UNLOCK();
  xpp_host_wake();
}

/* the GUI closed the window it showed for w (like iconifying it) */
XPP_API void xpp_set_mapped(unsigned long w, int mapped)
{ LOCK(); if (res(w)) { R[w].mapped = mapped; R[w].serial++; } g_dirty++; UNLOCK(); }
