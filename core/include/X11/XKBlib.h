/* Minimal XKBlib.h: XPP calls only XkbBell (for the bell). */
#ifndef _XKBLIB_H_
#define _XKBLIB_H_
#include <X11/Xlib.h>
Bool XkbBell(Display *display, Window window, int percent, Atom name);
#endif
