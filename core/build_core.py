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
  3. compile every source in the upstream Makefile's SOURCES list together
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

# (file, function) whose definition is renamed to <function>__xpp_orig.
RENAMES = [
    ("pop_list.c", "pop_up_list"),
    ("pop_list.c", "two_choice"),
    ("pop_list.c", "respond_box"),
    ("pop_list.c", "message_box"),
    ("pop_list.c", "do_string_box"),
    ("ggets.c", "new_string"),
    ("ggets.c", "plintf"),
    ("dialog_box.c", "get_dialog"),
    ("choice_box.c", "do_choice_box"),
    ("init_conds.c", "file_selector"),
    ("main.c", "do_events"),
    ("menudrive.c", "xpp_hlp"),
    ("menudrive.c", "edit_xpprc"),
    ("my_rhs.c", "main"),
]

# Small fixes to upstream bugs that would take the whole application
# down (XPP itself crashes the same way): (file, old text, new text).
PATCHES = [
    # Numerics > stocHast > fIt data with an empty column/variable list
    ("do_fit.c", "  item=get_first(collist,\" ,\");\n\n  if(item[0]==0)return;",
                 "  item=get_first(collist,\" ,\");\n\n  if(item==NULL||item[0]==0)return;"),
    ("do_fit.c", "  item=get_first(varlist,\" ,\");\n  if(item[0]==0)return;",
                 "  item=get_first(varlist,\" ,\");\n  if(item==NULL||item[0]==0)return;"),
    # AUTO: close fort.8 before renaming it to <model>.s.  XPP left it open
    # (the fclose is commented out); Windows cannot rename an open file, so
    # <model>.s was never written and continuing from a labelled point (e.g.
    # periodic orbits from a Hopf point) crashed.  On macOS/Linux the rename
    # worked but the file's last buffered block could be missing.
    ("auto_nox.c", "  char string[1000];\n  /*    if(fp8_is_open){\n      fclose(fp8);\n      fp8_is_open=0;\n    }\n  */",
                   "  char string[1000];\n  if(fp8_is_open){\n      fclose(fp8);\n      fp8_is_open=0;\n    }\n"),
    # rename() does not replace an existing file on Windows
    ("auto_nox.c", "void renamef(old,new)\nchar *old,*new;\n{\n rename(old,new);\n}",
                   "void renamef(old,new)\nchar *old,*new;\n{\n remove(new);\n rename(old,new);\n}"),
    # file copies: do nothing (instead of crashing) when a file is missing
    ("auto_nox.c", " fo=fopen(old,\"r\");\n fn=fopen(new,\"w\");\n",
                   " fo=fopen(old,\"r\");\n if(fo==NULL){plintf(\"Cannot read %s\\n\",old);return;}\n"
                   " fn=fopen(new,\"w\");\n if(fn==NULL){plintf(\"Cannot write %s\\n\",new);fclose(fo);return;}\n"),
    ("auto_nox.c", " fo=fopen(old,\"r\");\n fn=fopen(new,\"r\");\n if(fn==NULL){",
                   " fo=fopen(old,\"r\");\n if(fo==NULL)return;\n fn=fopen(new,\"r\");\n if(fn==NULL){"),
]

# AUTO's scratch files (fort.3/7/8/9 and the <model>.b/.d/.s copies made
# from them) are opened in binary mode.  AUTO finds a restart label by
# seeking backwards byte by byte (fseek(fp3,-2,SEEK_CUR)); in Windows text
# mode "\r\n" translation breaks that, AUTO misreads the solution header and
# continuing from a labelled point (periodic orbits from a Hopf point, ...)
# crashes.  "b" is a no-op on macOS and Linux.  Every occurrence is replaced.
BINARY_FOPEN = [
    ("gogoauto.c", 'fopen(fort3,"r")', 'fopen(fort3,"rb")'),
    ("gogoauto.c", 'fopen(fort3,"w+")', 'fopen(fort3,"w+b")'),
    ("gogoauto.c", 'fopen(fort7,"w")', 'fopen(fort7,"wb")'),
    ("gogoauto.c", 'fopen(fort9,"w")', 'fopen(fort9,"wb")'),
    ("autlib1.c", 'fopen(fort8,"w")', 'fopen(fort8,"wb")'),
    ("auto_nox.c", 'fopen(old,"r")', 'fopen(old,"rb")'),
    ("auto_nox.c", 'fopen(new,"w")', 'fopen(new,"wb")'),
    ("auto_nox.c", 'fopen(new,"r")', 'fopen(new,"rb")'),
    ("auto_nox.c", 'fopen(TMPSWAP,"w")', 'fopen(TMPSWAP,"wb")'),
]

DEFINES = ["-DNOERRNO", "-DNON_UNIX_STDIO", "-DAUTO", "-DCVODE_YES",
           "-DMYSTR1=8.0", "-DMYSTR2=0"]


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


def upstream_sources():
    mk = open(os.path.join(UPSTREAM, "Makefile")).read()
    block = mk.split("SOURCES", 1)[1].split("OBJECTS", 1)[0]
    return re.findall(r"[A-Za-z_0-9-]+\.c", block)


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
    for fn, old, new in BINARY_FOPEN:
        p = os.path.join(BUILD, fn)
        text = open(p, encoding="latin-1").read()
        if old not in text:
            sys.exit("build_core: binary-mode patch for %s no longer applies: %s" % (fn, old))
        open(p, "w", encoding="latin-1").write(text.replace(old, new))
    for fn in ("nox11.c", "headless.c", "lock.c", "console.c", "xpp_host.h", "xpp_force.h"):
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
    srcs = upstream_sources() + ["nox11.c", "headless.c", "lock.c", "console.c"]

    cflags = ["-std=gnu99", "-w", "-fcommon", "-O0" if a.debug else "-O2", "-g" if (a.debug or a.symbols) else "-g0",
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
        ldflags += ["-shared", "-pthread"]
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
