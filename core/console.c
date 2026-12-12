/*
 * console.c -- capture everything XPP and AUTO write to the terminal.
 *
 * XPP prints to stdout/stderr all over the place (plintf, and plain
 * printf/fprintf in the parser, the integrators and AUTO).  When the GUI
 * calls xpp_capture_output(), file descriptors 1 and 2 are pointed at a
 * pipe; xpp_read_output() (called on a GUI reader thread) returns what
 * arrives, and also copies it to the original terminal when there is
 * one, so running XPP from a shell still prints there as before.
 *
 * Everything goes through the C runtime the core is linked against, so
 * the redirection covers exactly the streams XPP writes to.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#ifdef _WIN32
#include <io.h>
#define pipe2(f) _pipe((f), 1 << 16, _O_BINARY)
#define dup _dup
#define dup2 _dup2
#define read _read
#define write _write
#define close _close
#define fileno _fileno
#else
#include <unistd.h>
#define pipe2(f) pipe(f)
#endif

#include "xpp_host.h"

int xpp_output_captured = 0;
static int g_rd = -1, g_orig = -1;

XPP_API int xpp_capture_output(void)
{
  int fds[2];
  if (xpp_output_captured) return 1;
  fflush(stdout);
  fflush(stderr);
#ifdef _WIN32
  /* a GUI-subsystem process starts without valid standard streams */
  if (fileno(stdout) < 0) freopen("NUL", "w", stdout);
  if (fileno(stderr) < 0) freopen("NUL", "w", stderr);
#endif
  if (pipe2(fds) != 0) return 0;
  g_orig = dup(fileno(stdout));
  if (dup2(fds[1], fileno(stdout)) < 0) { close(fds[0]); close(fds[1]); return 0; }
  dup2(fds[1], fileno(stderr));
  close(fds[1]);
  setvbuf(stdout, NULL, _IONBF, 0);
  setvbuf(stderr, NULL, _IONBF, 0);
  g_rd = fds[0];
  xpp_output_captured = 1;
  return 1;
}

/* Blocks until output arrives; returns bytes read, 0 at end. */
XPP_API int xpp_read_output(char *buf, int n)
{
  int k;
  if (g_rd < 0) return 0;
  k = (int)read(g_rd, buf, (unsigned)n);
  if (k > 0 && g_orig >= 0) {
    if (write(g_orig, buf, (unsigned)k) < 0) { close(g_orig); g_orig = -1; }
  }
  return k < 0 ? 0 : k;
}
