# XPPGUI — a native interface for XPPAUT

XPPAUT 8.5.2 [10.1137/1.9780898718195] with its X11 windows replaced by a native Qt
interface, packaged as a standalone app for macOS (universal: Apple Silicon
and Intel) and Windows (x64). No X server, XQuartz or Xming is needed.

The numerics and every command are XPPAUT's own C code, apart from the
additions and fixes to AUTO described below. Menus, dialogs, panels and the
plot are new.

XPPGUI has its own version number. The XPPAUT version it contains is in the
title of each release and in Help › About XPPGUI.

> **Use at your own risk.** This interface is experimental and has not been
> thoroughly tested. It may crash, behave differently from the original
> XPPAUT, or give wrong results. Check anything important against the
> original XPPAUT. It is provided "as is", without warranty of any kind (see
> `LICENSE`, GPL-2.0, sections 11 and 12).

| Download | Contents |
| --- | --- |
| `XPPGUI-macOS-universal.zip` | `XPPGUI.app`, universal binary (arm64 + x86_64), macOS 11 or later |
| `XPPGUI-Windows-x64.zip` | folder `XPPGUI` with `XPPGUI.exe`, Windows 10 or later |
| `XPPGUI-Linux-x86_64.tar.xz` | `XPPGUI/XPPGUI`, glibc 2.28 or later |

## Getting the apps

Download them from this repository's **Releases** page. Each release is
built and tested by GitHub Actions (`.github/workflows/build.yml`): pushing
a tag such as `v1.0.0` (it must match `xppgui/__init__.py`) builds the three apps, runs the self-test on Apple
Silicon and Intel Macs, Windows and Linux, and attaches the apps to a
release. Every push to `main` runs the same builds and tests without making
a release.

## Running

**macOS:** unzip and move `XPPGUI.app` to Applications. The app is not
notarized by Apple, so the first launch needs one of these:

- Control-click the app and choose **Open**.
- If macOS says it "cannot be verified", go to System Settings ›
  Privacy & Security and choose **Open Anyway**.
- From a terminal, run `xattr -dr com.apple.quarantine /Applications/XPPGUI.app`.

You can double-click `.ode` files once XPPGUI is set as their default app.

**Windows:** unzip anywhere and run `XPPGUI\XPPGUI.exe`. Keep the `runtime` folder
next to it. SmartScreen may ask once (More info › Run anyway).

Both builds ask for an `.ode` file on start. Example models are bundled, and
the open dialog starts in that folder. From a terminal you can run
`XPPGUI model.ode`, with XPP's usual command-line options. `-silent` runs without a
window, as in XPP, and `-script file.xps` runs an XPP script.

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
  Save and Clear. Started from a shell, XPPGUI also still prints there.
- **AUTO window.** Its buttons press XPP's AUTO buttons. The diagram,
  stability circle and info line are XPP's drawings. Grab, clicks and arrow
  keys go to XPP. See [Help with AUTO](#help-with-auto) for what is added.
- **Dialogs.** XPP's pop-up menus, prompts, forms (Range integrate, AUTO
  numerics, …), yes/no boxes and file selector become native dialogs.
  Keys work as in XPP: in a form, Enter moves to the next field and Tab
  accepts the form (XPP's `-msstyle` option swaps them); in a one-field
  prompt or a check list, Enter or Tab accepts; Esc cancels.
  Form fields that XPP backs with a name list get a completing drop-down.
  Any key answers a yes/no question, and only Y means yes: `F Q Y` quits. Any
  key closes a message, and a key that is not in a menu closes the menu. Arrow
  keys and Enter also work in menus, which XPP's own menus do not have.
- **Keys in the panels.** In a value field, Enter sets the value and goes to the
  next field, Tab applies them all, and Esc leaves the field. Click a row in the
  Data tab to use the keys of XPP's data browser (F Find, G Get, P Replace, …);
  Esc goes back to the plot. All other keys go to XPP's menu, wherever you
  clicked last, except in a text field.
- **Other XPP windows.** The array plot, animator, calculator, equation
  editor, text viewer, torus chooser and so on open as windows drawn by
  XPP itself, with themed buttons. Input is delivered to XPP.

Open another model with File › Open. It opens in a new XPPGUI window, because
XPP keeps one model per process. A window can start at most three new ones
within ten seconds.

## Help with AUTO

These are not in the original XPPAUT:

- **Why did it stop at MX?** A note under the diagram explains each MX (no
  convergence) in terms of the step that failed: which tolerance was missed
  and by how much, or that the equations gave a value that is not a number,
  or that the starting point is not accurate enough.
- **What helps?** This button tries several numerics settings from the MX
  point (Ntst, Dsmin, tolerances, Newton iterations), each for a short run
  that is then removed. It lists which ones really get past the point. Turning
  round and going back along the branch does not count. *Use and go on*
  continues with the one you choose.
- **Orbits of infinite period.** A branch of periodic orbits stops once its
  period keeps doubling while the parameter and the size of the orbit stand
  still. XPPAUT itself goes on to periods of 10⁹ and beyond, where the orbits mean
  nothing, until it fails with MX. The end is named as a SNIC or a probable
  homoclinic orbit. Extend goes on regardless; `XPPGUI_NOPERIODSTOP=1` switches
  the stop off.
- **Homoclinic orbits in two parameters.** At a homoclinic end, one button
  imports the orbit and its saddle and starts AUTO's homoclinic continuation.
- **Special points** are listed beside the diagram. Click one to grab it.
- **Undo run** removes the points of the last run. **Other way** repeats a
  run from its first point in the opposite direction.
- **Nothing is lost in a crash.** The diagram is saved after every run. If XPPGUI
  ends unexpectedly, it offers to restore the diagram the next time you open
  the same model.
- Each window has its own folder for AUTO's files (`fort.*`, `<model>.b`, `.d`,
  `.s`), so several windows can run AUTO at once. The folder is deleted when
  you quit. Use File › Save diagram to keep a diagram.

AUTO does not use XPP's integration method. Changing it (Numerics › Method)
cannot cure an MX, except by giving a more accurate orbit to start from.

## How it works

```
upstream/xppaut/     unmodified XPPAUT source (github.com/Ermentrout/xppaut)
core/nox11.c         the ~85 Xlib calls XPP makes, implemented in-process:
                     windows, GCs and fonts are table entries; drawing calls
                     become per-window display lists; XOR drawing toggles an
                     overlay; events come from a queue the GUI fills; XGetImage
                     rasterises in software so GIF export still works
core/headless.c      XPP's dialog primitives (pop_up_list, new_string,
                     do_string_box, two_choice, respond_box, get_dialog,
                     do_choice_box, file_selector, message_box) as requests to
                     the GUI; type-ahead keys answer them first, as in XPP;
                     plus read/write access to XPP's state for the panels
core/auto_help.c     the help with AUTO: MX reports and trials, the stop at
                     infinite period, homoclinic start, undo, save and load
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
  recovery.py        the copy of the AUTO diagram kept for after a crash
  selftest.py        end-to-end check, run with XPPGUI --selftest DIR
packaging/           launcher.c, build_bundle.py (assembles the apps)
tools/harvest_menus.py   records XPP's menu tree into xppgui/menus.json
tests/               sweep.py (every command, headless) and pytest wrappers
```

XPP's menu handlers, integrators, nullclines, the browser and every other
command run unmodified. The code that drew X windows and read X events is
replaced, and AUTO has the additions above and the fixes below. AUTO's own
numerics are unchanged.

## Fixes to XPPAUT

`core/build_core.py` applies these to the copied sources (upstream stays
untouched):

- **AUTO crashed at label 10000.** The label was written into a buffer with
  room for four digits. Labels go on counting from run to run, so long
  sessions got there. Restarting from such a label failed too, because the
  numbers in AUTO's solution file ran together.
- **AUTO errors ended the program**, for example Ncol above 7. Now they end
  the run and the diagram stays.
- **AUTO froze** when a step size became NaN: it retried for ever, and Esc had
  no effect.
- **Start of homoclinic runs.** The starting orbit was interpolated with the
  wrong weights.
- **Loading a cut-off diagram file** never ended.
- **Long diagrams** took quadratic time to build.
- **AUTO on Windows.** Its scratch files are opened in binary mode, because it
  finds restart labels by seeking backwards byte by byte. File copies check
  that the file opened.
- **Curve fitting.** Numerics › stocHast › fIt data with an empty column or
  variable list crashed.

## Building

All three apps are cross-built on any machine with Python 3.10+:

```
pip install ziglang==0.17.0 PySide6-Essentials==6.7.3
python packaging/build_bundle.py --target macos     # dist/XPPGUI-macOS-universal.zip
python packaging/build_bundle.py --target windows   # dist/XPPGUI-Windows-x64.zip
python packaging/build_bundle.py --target linux     # dist/XPPGUI-Linux-x86_64.tar.xz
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
python -m pytest tests             # commands, AUTO, the window, example models
```

## Status

- Tested here on Linux, from source and as the bundled app. The self-test
  (`XPPGUI --selftest`) passes 20/20 checks. The sweep runs all 185 menu commands
  headless, and every one returns to XPP's main loop.
- Integrating the 166 example models gives the same numbers, to all printed
  digits, as the original XPPAUT 8.5.2 in batch mode for 154 of them. XPP itself rejects
  8, and 4 are not comparable: batch mode does a range run or leaves out the
  time column.
- The self-test also passes 20/20 on GitHub's Windows, Apple Silicon and Intel
  Mac machines, without a visible window. The tests of the additions under
  "Help with AUTO" run on Linux only.
- If anything goes wrong, XPPGUI writes `xppgui-crash.log` and shows a dialog.
  The log is in `%LOCALAPPDATA%\XPPGUI` on Windows, `~/Library/Logs/XPPGUI` on
  macOS and `~/.local/state/xppgui` on Linux. If XPPAUT stops while loading a
  model, its last messages are shown.
- XPP's own buttonless windows (kinescope playback, the animator, array
  plots) work but keep XPP's drawing style.

## License

GPL-2.0, as XPPAUT. Qt/PySide6 are LGPL-3.0; CPython is under the PSF license.
