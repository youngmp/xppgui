#!/usr/bin/env python3
"""
Build the headless XPPAUT core as a shared library.

    python core/build_core.py                    # native build
    python core/build_core.py --target macos-universal
    python core/build_core.py --target windows   # MinGW gcc on Windows (MSYS2)
    python core/build_core.py --cc "zig cc -target x86_64-windows-gnu" --target windows

Steps:
  1. copy the unmodified upstream sources (upstream/xppaut) to build/core-src;
  2. rename the definitions XPP's dialogs, main loop and helpers so that
     the replacements in core/headless.c take over (RENAMES below);
  3. compile every source in the upstream Makefile's OBJECTS list together
     with core/nox11.c and core/headless.c, using the vendored X11 headers
     in core/include, and link libxppcore.{so,dylib} or xppcore.dll into
     xppgui/lib/.

No X11 installation is needed at build or run time.
"""
import argparse
import concurrent.futures as cf
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
UPSTREAM = os.path.join(ROOT, "upstream", "xppaut")
BUILD = os.path.join(ROOT, "build", "core-src")
OUTDIR = os.path.join(ROOT, "xppgui", "lib")

# files in this folder that are compiled with the upstream sources
OWN_SOURCES = ["nox11.c", "headless.c", "lock.c", "console.c", "auto_help.c"]

# (file, function) whose definition is renamed to <function>__xpp_orig.
# Of the pairs like new_string and new_string_x, only the second is replaced:
# the first is a wrapper that records the answer for File > recOrd script.
RENAMES = [
    ("pop_list.c", "pop_up_list"),
    ("pop_list.c", "two_choice_x"),
    ("pop_list.c", "respond_box"),
    ("pop_list.c", "message_box"),
    ("pop_list.c", "do_string_box_x"),
    ("ggets.c", "new_string_x"),
    ("ggets.c", "plintf"),
    ("dialog_box.c", "get_dialog_x"),
    ("choice_box.c", "do_choice_box"),
    ("init_conds.c", "file_selector_x"),
    ("main.c", "do_events"),
    ("menudrive.c", "xpp_hlp"),
    ("menudrive.c", "edit_xpprc"),
    ("my_rhs.c", "main"),
]

# Small fixes to upstream bugs that would take the whole application
# down (XPP itself crashes the same way): (file, old text, new text).
PATCHES = [
    # --- AUTO; the ah_ functions are in auto_help.c ---
    # labels from 10000 on wrote past the end of this buffer and crashed
    ("auto_nox.c", "  char bob[5];\n", "  char bob[16];\n"),
    # why did Newton's method fail?  Record its iterations
    ("autlib1.c", " L1:\n  dsold = *rds;\n  rap->dsold = dsold;\n  dds = 1. / *rds;\n",
     " L1:\n  dsold = *rds;\n  rap->dsold = dsold;\n  dds = 1. / *rds;\n  ah_try((int)iap->ntot, dsold);\n"),
    ("autlib1.c", "    if (rdrlm <= epsl && rdumx <= epsu) {\n",
     "    ah_iter(rdrlm, rdumx);\n    if (rdrlm <= epsl && rdumx <= epsu) {\n"),
    ("autlib1.c", " L1:\n  dsold = *rds;\n  rap->dsold = dsold;\n  nitps = 0;\n",
     " L1:\n  dsold = *rds;\n  rap->dsold = dsold;\n  nitps = 0;\n  ah_try((int)iap->ntot, dsold);\n"),
    ("autlib1.c", "    if (done && rdumx < epsu) {\n",
     "    ah_iter(rdrl, rdumx);\n    if (done && rdumx < epsu) {\n"),
    ("autlib1.c", "  contae(iap, rap, &rds, rlcur, rlold, rldot, u, uold, \n",
     "  ah_locate(1);\n  contae(iap, rap, &rds, rlcur, rlold, rldot, u, uold, \n"),
    ("autlib1.c", "  contbv(iap, rap, par, icp, funi, &rds, rlcur, rlold, &\n",
     "  ah_locate(1);\n  contbv(iap, rap, par, icp, funi, &rds, rlcur, rlold, &\n"),
    # stop a branch of orbits whose period grows without bound
    ("autlib1.c", "    loopflag = auto_loop_check((long)ibr, (long)ntot, nlc, lc);\n  }\n  /* here is another",
     "    loopflag = auto_loop_check((long)ibr, (long)ntot, nlc, lc);\n"
     "    if (ips == 2 && abs(isw) != 2 && ah_period(iap, rap, ndxloc, ups, par[icp[0]], par[10])) loopflag = 1;\n"
     "  }\n  /* here is another"),
    ("auto_nox.c", "    go_go_auto(); /*", "    xpp_run_auto(); /*"),
    ("auto_nox.c", "if(classify_cycle_ends()>0", "if(!ah_quiet&&classify_cycle_ends()>0&&ah_end_found()"),
    # start of a homoclinic run: the weight between two stored points was not
    # divided by their distance, and times beyond the last point were not set
    ("auto_nox.c", "      lam=ts-storage[0][i];\n",
     "      lam=(ts-storage[0][i])/(storage[0][ip]-storage[0][i]);\n"),
    ("auto_nox.c", "  ts=fmod(t*p+HOMO_SHIFT,p);\n",
     "  ts=fmod(t*p+HOMO_SHIFT,p);\n  for(j=0;j<n;j++)u[j]=storage[j+1][storind-1];\n"),
    ("auto_nox.c", "  int opn=NO_OPEN_3,cls=OVERWRITE;\n  int flag;\n  Auto.irs=0;\n",
     "  int opn=NO_OPEN_3,cls=OVERWRITE;\n  int flag;\n"
     "  if(!ah_homoclinic_fits()){respond_box(\"OK\",\"Too many variables for homoclinic (24) or heteroclinic (12) orbits\");return;}\n"
     "  Auto.irs=0;\n"),
    # a cut-off file was read for ever
    ("diagram.c", "    fscanf(fp,\"%d %d %d %d %d %d %d %d %d %d %d %d\",\n"
                  "\t   &calc,&ibr,&ntot,&itp,&lab,&index,&nfpar,\n\t   &icp1,&icp2,&icp3,&icp4,&flag2);",
                  "    if(fscanf(fp,\"%d %d %d %d %d %d %d %d %d %d %d %d\",\n"
                  "\t   &calc,&ibr,&ntot,&itp,&lab,&index,&nfpar,\n\t   &icp1,&icp2,&icp3,&icp4,&flag2)!=12){\n"
                  "      plintf(\"The diagram file is incomplete\\n\");return flag?1:-1;}"),
    # the first point is overwritten in place, also by two-parameter runs,
    # whose points have more components
    ("diagram.c", "  NBifs=1;\n  bifd=", "  NBifs=1;\n  bif_tail=NULL;\n  if(n<NAUTO)n=NAUTO;\n  bifd="),
    # walk to the end of the diagram once, not for every new point
    ("diagram.c", "void start_diagram(n)\n",
     "static DIAGRAM *bif_tail=NULL;\nvoid ah_diagram_changed(void){bif_tail=NULL;}\n\nvoid start_diagram(n)\n"),
    ("diagram.c", " d=bifd;\n while(d->next != NULL){\n   d=(d->next);\n }\n d->next=(DIAGRAM *)malloc(sizeof(DIAGRAM));\n dnew=d->next;\n",
     " d=bif_tail?bif_tail:bifd;\n while(d->next != NULL){\n   d=(d->next);\n }\n d->next=(DIAGRAM *)malloc(sizeof(DIAGRAM));\n dnew=d->next;\n bif_tail=dnew;\n"),
    # scripts pause by waiting on the X connection, which does not exist here
    ("pop_list.c", "          FD_ZERO(&rd);\n          FD_SET(ConnectionNumber(display),&rd);\n"
                   "          tv.tv_sec=ms/1000;\n          tv.tv_usec=(ms%1000)*1000;\n"
                   "          select(ConnectionNumber(display)+1,&rd,NULL,NULL,&tv);\n",
                   "          extern void xpp_nap_ms(int);\n          xpp_nap_ms(ms>20?20:ms);\n"),
    ("pop_list.c", "          fd_set rd;\n          struct timeval tv;\n", ""),
    # tell headless.c whether a window has a button that dismisses it
    ("pop_list.c", "void wm_register_close(Window top,Window btn)\n",
     "int xpp_has_close(Window top)\n{\n  int i;\n  for(i=0;i<MAX_WM_CLOSE;i++)\n"
     "    if(top!=0&&wm_close_tab[i].top==top)return wm_close_tab[i].btn!=0;\n  return 0;\n}\n\n"
     "void wm_register_close(Window top,Window btn)\n"),
    # a K&R declaration of free() that contradicts <stdlib.h>
    ("simplenet.c", "void *free();\n", ""),
    # Numerics > stocHast > fIt data with an empty column/variable list
    ("do_fit.c", "  item=get_first(collist,\" ,\");\n\n  if(item[0]==0)return;",
                 "  item=get_first(collist,\" ,\");\n\n  if(item==NULL||item[0]==0)return;"),
    ("do_fit.c", "  item=get_first(varlist,\" ,\");\n  if(item[0]==0)return;",
                 "  item=get_first(varlist,\" ,\");\n  if(item==NULL||item[0]==0)return;"),
    # file copies: do nothing (instead of crashing) when a file is missing
    ("auto_nox.c", " fo=fopen(old,\"r\");\n fn=fopen(new,\"w\");\n",
                   " fo=fopen(old,\"r\");\n if(fo==NULL){plintf(\"Cannot read %s\\n\",old);return;}\n"
                   " fn=fopen(new,\"w\");\n if(fn==NULL){plintf(\"Cannot write %s\\n\",new);fclose(fo);return;}\n"),
]

# Replacements of every occurrence.
#
# AUTO's scratch files (fort.3/7/8/9 and the <model>.b/.d/.s copies made
# from them) are opened in binary mode.  AUTO finds a restart label by
# seeking backwards byte by byte (fseek(fp3,-2,SEEK_CUR)); in Windows text
# mode "\r\n" translation breaks that, AUTO misreads the solution header and
# continuing from a labelled point (periodic orbits from a Hopf point, ...)
# crashes.  "b" is a no-op on macOS and Linux.  Every occurrence is replaced.
REPLACE_ALL = [
    # a step size that is not a number was retried for ever
    ("autlib1.c", "if (fabs(*rds) < dsmin)", "if (!(fabs(*rds) >= dsmin))"),
    # Esc or ABORT also ends the trials of xpp_auto_diagnose()
    ("auto_x11.c", "*iflag=1;", "*iflag=1;ah_user_stop=1;"),
    # an error inside AUTO ends the run, not the program
    ("autlib1.c", "exit(0);", "ah_stop();"),
    ("autlib1.c", "exit(1);", "ah_stop();"),
    ("autlib2.c", "exit(0);", "ah_stop();"),
    ("autlib4.c", "exit(0);", "ah_stop();"),
    ("autlib1.c", "  istop = iap->istop;\n  if (istop == 1) {\n    *q = 0.;\n",
     "  istop = iap->istop;\n  if (istop != 1) ah_locate(0);\n  if (istop == 1) {\n    *q = 0.;\n"),
    # keep the numbers in the solution file apart when they need 5 digits
    ("autlib1.c", 'fprintf(fp8,"%5ld"', 'fprintf(fp8," %4ld"'),
    # the folder of AUTO's files (each window has its own)
    ("auto_nox.c", 'char* HOME = getenv("HOME");', 'char* HOME = ah_auto_dir();'),
    ("gogoauto.c", 'fopen(fort7,"w")', 'fopen(fort7,"wb")'),
    ("gogoauto.c", 'fopen(fort9,"w")', 'fopen(fort9,"wb")'),
    ("autlib1.c", 'fopen(fort8,"w")', 'fopen(fort8,"wb")'),
    ("auto_nox.c", 'fopen(old,"r")', 'fopen(old,"rb")'),
    ("auto_nox.c", 'fopen(new,"w")', 'fopen(new,"wb")'),
    ("auto_nox.c", 'fopen(new,"r")', 'fopen(new,"rb")'),
    ("auto_nox.c", 'fopen(TMPSWAP,"w")', 'fopen(TMPSWAP,"wb")'),
]

DEFINES = ["-DNOERRNO", "-DNON_UNIX_STDIO", "-DAUTO", "-DCVODE_YES"]


# XPP is K&R-era C; recent clang and gcc 14 turn these into errors.
LENIENT = ["-Wno-error=implicit-function-declaration", "-Wno-error=int-conversion",
           "-Wno-error=incompatible-pointer-types", "-Wno-error=implicit-int",
           "-Wno-error=return-type", "-Wno-error=incompatible-function-pointer-types",
           "-Wno-error=int-to-pointer-cast", "-Wno-error=deprecated-non-prototype",
           "-Wno-error=declaration-missing-parameter-type"]


def supported_flags(cc, flags):
    """The subset of flags the compiler accepts (each one is tried)."""
    import tempfile
    ok = []
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "t.c")
        open(src, "w").write("int main(void){return 0;}\n")
        for f in flags:
            r = subprocess.run(cc + ["-Werror", f, "-c", src, "-o", os.path.join(d, "t.o")],
                               capture_output=True)
            if r.returncode == 0:
                ok.append(f)
    return ok


def upstream_makefile():
    return open(os.path.join(UPSTREAM, "Makefile")).read()


def upstream_sources():
    """The files the upstream Makefile compiles: its OBJECTS list (SOURCES
    is only used to pack its tar file and leaves some out)."""
    block = re.search(r"^OBJECTS\s*=(.*?[^\\])\n", upstream_makefile(), re.M | re.S).group(1)
    return [o + ".c" for o in re.findall(r"([A-Za-z_0-9-]+)\.o", block)]


def upstream_version():
    """("8.5", "2") for XPPAUT 8.5.2"""
    mk = upstream_makefile()
    return tuple(re.search(r"^%s=(\S+)" % k, mk, re.M).group(1) for k in ("MAJORVER", "MINORVER"))


def comment_spans(text):
    return [(m.start(), m.end()) for m in re.finditer(r"/\*.*?\*/", text, re.S)]


def rename_definition(text, name):
    """Rename the first definition (not prototype, not inside a comment)."""
    spans = comment_spans(text)
    pat = re.compile(r"^[ \t]*([A-Za-z_][\w \t\*]*?[\s\*])?(%s)(\s*\()" % re.escape(name), re.M)
    for m in pat.finditer(text):
        pos = m.start(2)
        if any(a <= pos < b for a, b in spans):
            continue
        # a definition reaches '{' before any ';' (K&R parameter
        # declarations contain ';' after the ')', so look only up to ')')
        close = text.find(")", m.end(3))
        after = text[close + 1:close + 400]
        nxt_brace = after.find("{")
        nxt_semi = after.find(";")
        is_knr = re.match(r"\s*[A-Za-z_]", after) and nxt_brace >= 0
        if nxt_brace >= 0 and (nxt_semi < 0 or nxt_brace < nxt_semi or is_knr):
            return text[:pos] + name + "__xpp_orig" + text[m.end(2):], True
    return text, False


def prepare_sources():
    if os.path.isdir(BUILD):
        shutil.rmtree(BUILD)
    shutil.copytree(UPSTREAM, BUILD, ignore=shutil.ignore_patterns("*.o", "*.pdf", "*.jar"))
    for fn, name in RENAMES:
        p = os.path.join(BUILD, fn)
        text = open(p, encoding="latin-1").read()
        text, ok = rename_definition(text, name)
        if not ok:
            sys.exit("build_core: could not find definition of %s in %s" % (name, fn))
        open(p, "w", encoding="latin-1").write(text)
    for fn, old, new in PATCHES:
        p = os.path.join(BUILD, fn)
        text = open(p, encoding="latin-1").read()
        if old not in text:
            sys.exit("build_core: patch for %s no longer applies" % fn)
        open(p, "w", encoding="latin-1").write(text.replace(old, new, 1))
    for fn, old, new in REPLACE_ALL:
        p = os.path.join(BUILD, fn)
        text = open(p, encoding="latin-1").read()
        if old not in text:
            sys.exit("build_core: replacement in %s no longer applies: %s" % (fn, old))
        open(p, "w", encoding="latin-1").write(text.replace(old, new))
    for fn in OWN_SOURCES + ["xpp_host.h", "xpp_force.h"]:
        shutil.copy(os.path.join(HERE, fn), BUILD)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default=None,
                    help="linux | macos | macos-universal | windows (default: this machine)")
    ap.add_argument("--cc", default=os.environ.get("CC"), help="C compiler command")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--out", default=None, help="output library path")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--symbols", action="store_true", help="optimised build with debug info")
    a = ap.parse_args()

    target = a.target
    if target is None:
        target = {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), "linux")
    cc = shlex.split(a.cc) if a.cc else (["clang"] if target.startswith("macos") else ["gcc"])

    prepare_sources()
    srcs = upstream_sources() + OWN_SOURCES

    major, minor = upstream_version()
    cflags = ["-DMYSTR1=" + major, "-DMYSTR2=" + minor, "-std=gnu99", "-w", "-fcommon", "-O0" if a.debug else "-O2", "-g" if (a.debug or a.symbols) else "-g0",
              "-fvisibility=hidden", "-I" + os.path.join(HERE, "include"), "-I" + BUILD,
              "-include", os.path.join(BUILD, "xpp_force.h")] + DEFINES + \
        supported_flags(cc, LENIENT)
    ldflags = []
    if target == "windows":
        libname = "xppcore.dll"
        cflags += ["-DSTRUPR", "-DNORAND48", "-DHAVEDLL", "-I" + os.path.join(HERE, "include-win")]
        ldflags += ["-shared", "-static-libgcc"]
    elif target.startswith("macos"):
        libname = "libxppcore.dylib"
        cflags += ["-DHAVEDLL", "-mmacosx-version-min=11.0"]
        ldflags += ["-dynamiclib", "-mmacosx-version-min=11.0", "-install_name", "@rpath/" + libname]
        if target == "macos-universal":
            cflags += ["-arch", "x86_64", "-arch", "arm64"]
            ldflags += ["-arch", "x86_64", "-arch", "arm64"]
    else:
        libname = "libxppcore.so"
        cflags += ["-fPIC", "-DHAVEDLL", "-pthread"]
        ldflags += ["-shared", "-pthread", "-Wl,--no-undefined"]
    libs = ["-lm"] + (["-ldl"] if target == "linux" else [])

    objdir = os.path.join(BUILD, "obj")
    os.makedirs(objdir, exist_ok=True)

    def compile_one(src):
        obj = os.path.join(objdir, src[:-2] + ".o")
        cmd = cc + cflags + ["-c", os.path.join(BUILD, src), "-o", obj]
        r = subprocess.run(cmd, capture_output=True, text=True)
        return src, obj, r.returncode, r.stderr

    objs, failed = [], []
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for src, obj, rc, err in ex.map(compile_one, srcs):
            if rc:
                failed.append((src, err))
            objs.append(obj)
    for src, err in failed:
        print("---- %s\n%s" % (src, err[-3000:]), file=sys.stderr)
    if failed:
        sys.exit("build_core: %d file(s) failed to compile" % len(failed))

    out = a.out or os.path.join(OUTDIR, libname)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cmd = cc + ldflags + objs + ["-o", out] + libs
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        print(r.stderr[-6000:], file=sys.stderr)
        sys.exit("build_core: link failed")
    print("built", out)


if __name__ == "__main__":
    main()
