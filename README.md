# XPP — a native interface for XPPAUT

XPPAUT 8 [10.1137/1.9780898718195] with its X11 windows replaced by a native Qt
interface, packaged as a standalone app for macOS (universal: Apple Silicon
and Intel) and Windows (x64). No X server, XQuartz or Xming is needed.

The numerics and every command are XPPAUT's own C code, unchanged. Menus,
dialogs, panels and the plot are new.

> **Use at your own risk.** This interface is experimental and has not been
> thoroughly tested. It may crash, behave differently from the original
> XPPAUT, or give wrong results. Check anything important against the
> original XPPAUT. It is provided "as is", without warranty of any kind (see
> `LICENSE`, GPL-2.0, sections 11 and 12).

| Download | Contents |
| --- | --- |
| `XPP-macOS-universal.zip` | `XPP.app`, universal binary (arm64 + x86_64), macOS 11 or later |
| `XPP-Windows-x64.zip` | folder `XPP` with `XPP.exe`, Windows 10 or later |
| `XPP-Linux-x86_64.tar.xz` | `XPP/XPP`, glibc 2.28 or later |

## Getting the apps

Download them from this repository's **Releases** page. Each release is
built and tested by GitHub Actions (`.github/workflows/build.yml`): pushing
a tag such as `v8.0.1` builds the three apps, runs the self-test on Apple
Silicon and Intel Macs, Windows and Linux, and attaches the apps to a
release. Every push to `main` runs the same builds and tests without making
a release.

## Running

**macOS:** unzip and move `XPP.app` to Applications. The app is not
notarized by Apple, so the first launch needs one of these:

- Control-click the app and choose **Open**.
- If macOS says it "cannot be verified", go to System Settings ›
  Privacy & Security and choose **Open Anyway**.
- From a terminal, run `xattr -dr com.apple.quarantine /Applications/XPP.app`.

You can double-click `.ode` files once XPP is set as their default app.

**Windows:** unzip anywhere and run `XPP\XPP.exe`. Keep the `runtime` folder
next to it. SmartScreen may ask once (More info › Run anyway).

Both builds ask for an `.ode` file on start. Example models are bundled, and
the open dialog starts in that folder. From a terminal you can run
`XPP model.ode`, with XPP's usual command-line options.

## The interface

- **Menu bar.** Every XPP command, grouped as Integrate, Phase plane,
  Graphics, Numerics and File. Each item shows its XPP key sequence and
  sends exactly those keys, for example Numerics › Method › CVode = `U M C`.
- **Tool bar.** Go (`I G`), Continue, Mouse, Erase, Restore, Fit, Xi vs t,
  Nullclines, Direction field, Equilibria, AUTO and Stop (Esc).
- **Left panel.** XPP's own menu column (main / File / Numerics). It follows
  XPP's state and shows the key for each entry.
- **Plot.** XPP's graphics window. Typing on it sends keys to XPP, so all
  of XPP's keyboard shortcuts work. Clicks, zoom boxes and mouse-picked
  initial conditions go to XPP as before.
- **Model panel.** Parameters, ICs, Equations, Data, BCs and Delays. These
  are XPP's top-button windows. Their Ok, Go, Cancel, Default, xvt, pp,
  arry, Find, Get, Replace, … buttons run XPP's handlers.
- **Sliders.** XPP's three parameter sliders. Dragging re-integrates, as in
  XPP.
- **Console.** At the bottom: everything XPP and AUTO print to the terminal
  (parser messages, equilibria and eigenvalues, AUTO's BR/PT/TY table,
  warnings), in order. It collapses to its header bar (click it, or
  Ctrl+\`), counts new lines while collapsed, and has Find, Follow, Copy,
  Save and Clear. Started from a shell, XPP also still prints there.
- **AUTO window.** Its buttons press XPP's AUTO buttons. The diagram,
  stability circle and info line are XPP's drawings. Grab, clicks and arrow
  keys go to XPP.
- **Dialogs.** XPP's pop-up menus, prompts, forms (Range integrate, AUTO
  numerics, …), yes/no boxes and file selector become native dialogs.
  Keys work as in XPP: in a form, Enter moves to the next field and Tab
  accepts the form (XPP's `-msstyle` option swaps them); in a one-field
  prompt or a check list, Enter or Tab accepts; Esc cancels.
  Form fields that XPP backs with a name list get a completing drop-down.
- **Other XPP windows.** The array plot, animator, calculator, equation
  editor, text viewer, torus chooser and so on open as windows drawn by
  XPP itself, with themed buttons. Input is delivered to XPP.

Open another model with File › Open. It opens in a new XPP window, because
XPP keeps one model per process. A window can start at most three new ones
within ten seconds.

## How it works

```
upstream/xppaut/     unmodified XPPAUT source (github.com/Ermentrout/xppaut)
core/nox11.c         the ~70 Xlib calls XPP makes, implemented in-process:
                     windows, GCs and fonts are table entries; drawing calls
                     become per-window display lists; XOR drawing toggles an
                     overlay; events come from a queue the GUI fills; XGetImage
                     rasterises in software so GIF export still works
core/headless.c      XPP's dialog primitives (pop_up_list, new_string,
                     do_string_box, two_choice, respond_box, get_dialog,
                     do_choice_box, file_selector, message_box) as requests to
                     the GUI; type-ahead keys answer them first, as in XPP;
                     plus read/write access to XPP's state for the panels
core/console.c       redirects XPP's stdout/stderr into a pipe the console reads
core/build_core.py   copies upstream, renames the replaced definitions,
                     applies a few crash fixes (below), builds libxppcore
xppgui/              the Qt (PySide6) interface
  core.py            ctypes binding; XPP runs on its own thread; GUI work is
                     queued onto that thread when XPP is idle
  render.py          paints display lists incrementally, forwards input
  mainwindow.py      main window, menus (from menus.json), tool bar
  dialogs.py         native dialogs for XPP's questions
  panels.py          parameters / ICs / BCs / delays / equations / data / sliders
  autowin.py         AUTO window
  selftest.py        end-to-end check, run with XPP --selftest DIR
packaging/           launcher.c, build_bundle.py (assembles the apps)
tools/harvest_menus.py   records XPP's menu tree into xppgui/menus.json
tests/               sweep.py (every command, headless) and pytest wrappers
```

XPP's menu handlers, integrators, AUTO, nullclines, the browser and every
other command run unmodified. Only the code that drew X windows and read X
events is replaced. That is why the commands behave as before.

## Fixes to XPPAUT

`core/build_core.py` applies these to the copied sources (upstream stays
untouched):

- **AUTO restarts on Windows.** XPP never closed `fort.8` before renaming
  it to `<model>.s`, and Windows can't rename an open file. AUTO also
  finds restart labels by seeking backwards byte by byte, which Windows'
  text-mode line endings break. Together, continuing from a labelled point
  crashed, for example periodic orbits from a Hopf point. Now `fort.8` is
  closed first, renames replace existing files, AUTO's scratch files are
  opened in binary mode, and file copies check that the file opened.
- **Curve fitting.** Numerics › stocHast › fIt data with an empty column or
  variable list crashed.

## Building

All three apps are cross-built on any machine with Python 3.10+:

```
pip install ziglang==0.17.0 PySide6-Essentials==6.7.3
python packaging/build_bundle.py --target macos     # dist/XPP-macOS-universal.zip
python packaging/build_bundle.py --target windows   # dist/XPP-Windows-x64.zip
python packaging/build_bundle.py --target linux     # dist/XPP-Linux-x86_64.tar.xz
```

The build downloads a standalone CPython 3.12 (python-build-standalone) and
the PySide6 wheels into `build/downloads`. It keeps only the parts the app
uses: QtCore, QtGui and QtWidgets (plus QtDBus where QtGui needs it), the
native and offscreen platform plugins, and the standard library minus the
packages XPP never imports (asyncio, email, http, xml, sqlite3, ssl, …),
as bytecode only. Downloads are about 28 MB for Windows, 35 MB for Linux
and 56 MB for macOS, which carries both architectures. It compiles the core and the
launcher with zig. For macOS it builds both architectures and merges every
Mach-O file into a universal binary.

`.github/workflows/build.yml` does the same on GitHub Actions. It then
ad-hoc signs and self-tests the app on Apple Silicon and Intel macOS and on
Windows, and attaches the apps to a release when a `v*` tag is pushed.

To run from source on any OS:

```
python core/build_core.py          # needs a C compiler (gcc, clang, or zig)
python -m xppgui model.ode
python -m pytest tests             # command sweep + GUI self-test
```

## Status

- Tested here on Linux, from source and as the bundled app. The self-test
  (`XPP --selftest`) passes 16/16 checks: integrate, nullclines,
  equilibria, forms, prompts, sliders, data browser, an AUTO
  continuation and the console. The sweep runs all 175 menu commands headless and every one
  returns to XPP's main loop.
- The Windows app was run under Wine 9.21 on a virtual display: started
  the way a double-click starts it (no console), the file dialog, a path
  with spaces, and the full self-test (16/16). It has not yet been run on
  real Windows.
- The macOS app was cross-built and checked statically: every Mach-O file
  is universal with a signed arm64 slice. It has not been run on macOS. The
  CI workflow runs the self-test on Apple Silicon and Intel Macs and on
  Windows.
- If anything goes wrong, XPP writes `xpp-crash.log` and shows a dialog.
  The log is in `%LOCALAPPDATA%\XPP` on Windows, `~/Library/Logs/XPP` on
  macOS and `~/.local/state/xpp` on Linux. If XPP stops while loading a
  model, its last messages are shown.
- XPP's own buttonless windows (kinescope playback, the animator, array
  plots) work but keep XPP's drawing style.

## License

GPL-2.0, as XPPAUT. Qt/PySide6 are LGPL-3.0; CPython is under the PSF license.
