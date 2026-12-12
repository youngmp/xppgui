/* Minimal Xos.h for the headless XPP core: XPP only needs the usual
   string/time/unistd declarations that the real Xos.h pulls in. */
#ifndef _XOS_H_
#define _XOS_H_
#include <sys/types.h>
#include <string.h>
#include <strings.h>
#include <time.h>
#ifndef _WIN32
#include <unistd.h>
#include <sys/time.h>
#endif
#endif
