/*
 * launcher.c -- the XPPGUI application executable (XPPGUI.app/Contents/MacOS/XPPGUI
 * on macOS, XPPGUI.exe on Windows).
 *
 * It loads the Python runtime bundled next to it, points it at that
 * runtime, and runs the xppgui package ("python -I -m xppgui ..."), passing
 * on any file names it was given.  Loading libpython dynamically keeps
 * this file free of Python headers, so it builds with any C compiler for
 * any target (build_bundle.py uses zig).
 *
 * Layout:
 *   macOS    XPPGUI.app/Contents/MacOS/XPPGUI
 *            XPPGUI.app/Contents/Resources/python/lib/libpython3.12.dylib
 *   Windows  XPPGUI/XPPGUI.exe
 *            XPPGUI/runtime/python312.dll
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#ifndef PYVER
#define PYVER "3.12"
#define PYVER_NODOT "312"
#endif

typedef void (*set_home_fn)(const wchar_t *);
typedef int (*main_fn)(int, wchar_t **);

#ifdef _WIN32
#include <windows.h>

static void fail(const wchar_t *msg)
{
  MessageBoxW(NULL, msg, L"XPPGUI", MB_ICONERROR | MB_OK);
  ExitProcess(1);
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmd, int show)
{
  wchar_t exe[MAX_PATH], home[MAX_PATH], dll[MAX_PATH];
  wchar_t **argv, **pyargv;
  wchar_t *slash;
  int argc, i, n = 0;
  HMODULE py;
  set_home_fn set_home;
  main_fn py_main;
  (void)inst; (void)prev; (void)cmd; (void)show;

  GetModuleFileNameW(NULL, exe, MAX_PATH);
  /* to open more windows.  _wputenv_s updates the C runtime's copy of the
     environment, which is what Python's os.environ is read from;
     SetEnvironmentVariableW alone is not seen there. */
  SetEnvironmentVariableW(L"XPPGUI_LAUNCHER", exe);
  _wputenv_s(L"XPPGUI_LAUNCHER", exe);
  wcscpy(home, exe);
  slash = wcsrchr(home, L'\\');
  if (slash) *slash = 0;
  wcscat(home, L"\\runtime");
  swprintf(dll, MAX_PATH, L"%ls\\python" PYVER_NODOT L".dll", home);
  SetDllDirectoryW(home);
  py = LoadLibraryW(dll);
  if (!py) fail(L"Cannot load the bundled Python runtime (runtime\\python" PYVER_NODOT L".dll).");
  set_home = (set_home_fn)GetProcAddress(py, "Py_SetPythonHome");
  py_main = (main_fn)GetProcAddress(py, "Py_Main");
  if (!set_home || !py_main) fail(L"The bundled Python runtime is incomplete.");
  set_home(home);

  argv = CommandLineToArgvW(GetCommandLineW(), &argc);
  pyargv = (wchar_t **)calloc(argc + 5, sizeof(wchar_t *));
  pyargv[n++] = exe;
  pyargv[n++] = L"-I";
  pyargv[n++] = L"-m";
  pyargv[n++] = L"xppgui";
  for (i = 1; i < argc; i++) pyargv[n++] = argv[i];
  return py_main(n, pyargv);
}

#else  /* macOS (and Linux, for testing the layout) */
#include <dlfcn.h>
#include <limits.h>
#include <libgen.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#define LIBPY "/lib/libpython" PYVER ".dylib"
#define REL_HOME "/../Resources/python"
#else
#define LIBPY "/lib/libpython" PYVER ".so.1.0"
#define REL_HOME "/runtime"
#endif

typedef wchar_t *(*decode_fn)(const char *, size_t *);

int main(int argc, char **argv)
{
  char exe[PATH_MAX], real[PATH_MAX], home[PATH_MAX], lib[PATH_MAX], dir[PATH_MAX];
  void *py;
  set_home_fn set_home;
  main_fn py_main;
  decode_fn decode;
  wchar_t **pyargv;
  int i, n = 0;
#ifdef __APPLE__
  uint32_t size = sizeof exe;
  if (_NSGetExecutablePath(exe, &size) != 0) return 1;
#else
  ssize_t k = readlink("/proc/self/exe", exe, sizeof exe - 1);
  if (k < 0) return 1;
  exe[k] = 0;
#endif
  if (!realpath(exe, real)) strcpy(real, exe);
  setenv("XPPGUI_LAUNCHER", real, 1);   /* to open more windows */
  strcpy(dir, real);
  snprintf(home, sizeof home, "%s" REL_HOME, dirname(dir));
  if (realpath(home, dir)) strcpy(home, dir);
  snprintf(lib, sizeof lib, "%s" LIBPY, home);
  py = dlopen(lib, RTLD_NOW | RTLD_GLOBAL);
  if (!py) { fprintf(stderr, "XPPGUI: cannot load %s: %s\n", lib, dlerror()); return 1; }
  set_home = (set_home_fn)dlsym(py, "Py_SetPythonHome");
  py_main = (main_fn)dlsym(py, "Py_Main");
  decode = (decode_fn)dlsym(py, "Py_DecodeLocale");
  if (!set_home || !py_main || !decode) { fprintf(stderr, "XPPGUI: incomplete Python runtime\n"); return 1; }
  set_home(decode(home, NULL));
  pyargv = (wchar_t **)calloc(argc + 5, sizeof(wchar_t *));
  pyargv[n++] = decode(real, NULL);
  pyargv[n++] = L"-I";
  pyargv[n++] = L"-m";
  pyargv[n++] = L"xppgui";
  for (i = 1; i < argc; i++) {
    if (strncmp(argv[i], "-psn_", 5) == 0) continue;   /* old Finder launches */
    pyargv[n++] = decode(argv[i], NULL);
  }
  return py_main(n, pyargv);
}
#endif
