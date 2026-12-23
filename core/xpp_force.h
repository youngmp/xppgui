/* Force-included into every XPP source file by build_core.py. */
#ifndef XPP_FORCE_H
#define XPP_FORCE_H
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
/* exit() inside XPP returns control to the host instead of ending the
   process (see xpp_exit in headless.c). */
void xpp_exit(int code);
#define exit(c) xpp_exit(c)

/* auto_help.c, called from the patched AUTO sources */
extern int ah_quiet, ah_user_stop;
void ah_try(int ntot, double ds);
void ah_iter(double erl, double eru);
void ah_locate(int on);
void ah_stop(void);
void ah_diagram_changed(void);
int ah_homoclinic_fits(void);
int ah_period();
int ah_end_found(void);
char *ah_auto_dir(void);
int xpp_run_auto(void);

#ifdef _WIN32
/* POSIX pieces XPP uses that MinGW lacks.  The functions that fork a
   browser/editor are replaced in headless.c, so these only need to
   compile. */
#include <sys/types.h>
#include <process.h>
#define fork() (-1)
#define wait(s) (0)
#endif
#endif
#ifdef XPP_TRACE_FOPEN
static FILE *xpp_trace_fopen(const char *p, const char *m, const char *where, int line)
{
  FILE *f = (fopen)(p, m);
  fprintf(stderr, "[fopen %s:%d] \"%s\" \"%s\" -> %s\n", where, line, p, m, f ? "ok" : "FAILED");
  return f;
}
#define fopen(p, m) xpp_trace_fopen((p), (m), __FILE__, __LINE__)
#endif
