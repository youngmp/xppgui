/*
 * lock.c -- the one lock that guards the fake X server's state, plus a
 * millisecond sleep.  Kept apart from nox11.c because on Windows
 * <windows.h> and the X11 headers cannot be included together.
 */
#ifdef _WIN32
#include <windows.h>
static CRITICAL_SECTION g_lock;
static volatile LONG g_init = 0;
static void init(void)
{
  if (InterlockedCompareExchange(&g_init, 1, 0) == 0) { InitializeCriticalSection(&g_lock); g_init = 2; }
  while (g_init != 2) Sleep(0);
}
void xpp_lock(void) { init(); EnterCriticalSection(&g_lock); }
void xpp_unlock(void) { LeaveCriticalSection(&g_lock); }
void xpp_nap_ms(int ms) { Sleep(ms); }

/* dlopen family for XPP's Load DLL */
static char g_dlerr[256];
void *dlopen(const char *file, int mode) { HMODULE h; (void)mode; h = LoadLibraryA(file); if (!h) snprintf(g_dlerr, sizeof g_dlerr, "cannot load %s", file); return (void *)h; }
void *dlsym(void *h, const char *name) { FARPROC p = GetProcAddress((HMODULE)h, name); if (!p) snprintf(g_dlerr, sizeof g_dlerr, "no symbol %s", name); return (void *)p; }
int dlclose(void *h) { return FreeLibrary((HMODULE)h) ? 0 : -1; }
char *dlerror(void) { return g_dlerr[0] ? g_dlerr : NULL; }
#else
#include <pthread.h>
#include <unistd.h>
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
void xpp_lock(void) { pthread_mutex_lock(&g_lock); }
void xpp_unlock(void) { pthread_mutex_unlock(&g_lock); }
void xpp_nap_ms(int ms) { usleep(ms * 1000); }
#endif
