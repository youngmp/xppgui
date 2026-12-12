/* Windows build: XPP's "Load DLL" uses dlopen/dlsym; win_compat.c maps
   them to LoadLibrary/GetProcAddress. */
#ifndef XPP_DLFCN_H
#define XPP_DLFCN_H
#define RTLD_LAZY 1
#define RTLD_NOW 2
#define RTLD_GLOBAL 0
#define RTLD_LOCAL 0
void *dlopen(const char *file, int mode);
void *dlsym(void *handle, const char *name);
int dlclose(void *handle);
char *dlerror(void);
#endif
