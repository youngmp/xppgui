"""
The checks behind test_auto.py and test_core.py.  XPP keeps one model per
process, so each case runs in its own: python tests/cases.py NAME FOLDER
"""
import math
import os
import sys
import time
import traceback

import driver
from driver import ODES, Xpp

# a homoclinic orbit at sig = 7/6 a (for small a, sig), a Hopf point at sig = a
HOMOCLINIC = """x'=y
y'=x*(1-x)-a*y+sig*x*y
par sig=.03,a=.05
init x=.99,y=0
@ total=200
done
"""


def close(a, b, tol):
    assert abs(a - b) < tol, "%r is not %r" % (a, b)


def read(name):
    with open(os.path.join(ODES, name)) as f:
        return f.read()


def morris_lecar(folder, **numerics):
    x = Xpp(folder, read("lecar.ode"))
    x.keys("i", "g")
    x.keys("i", "l")
    x.keys("i", "l")
    x.open_auto(Xmin=-.2, Xmax=.6, Ymin=-1, Ymax=1)
    settings = dict(Ntst=30, Nmax=400, NPr=50, Ds=.005, Dsmax=.01, Par_Min=-.2, Par_Max=.6)
    settings.update(numerics)
    x.numerics(**settings)
    return x


# ---- the core ------------------------------------------------------------
def export_line(folder):
    """A model with an export line (crashed in XPP 8.0)."""
    x = Xpp(folder, "x'=-x\ny'=yp\nyp=0\nexport {x,y} {yp}\ninit x=1\n@ total=1\ndone\n")
    x.keys("i", "g")
    close(x.call(x.core.browser_column, 1)[-1], math.exp(-1), 1e-5)


def cancelled_prompt(folder):
    """Typing ahead into a prompt and then cancelling it changes nothing."""
    x = Xpp(folder, "x'=-x\ninit x=1\n@ total=3\ndone\n")

    def cancel(q):
        q.value, q.result = q.value, 0
    x.ui.string = cancel
    x.keys("u", "t", "5")
    x.keys("Escape")
    del x.ui.string
    x.keys("i", "g")
    close(x.call(x.core.browser_column, 0)[-1], 3, 1e-5)


def panel_values(folder):
    x = Xpp(folder, "x'=-a*x\npar a=0.07,b=1e-20,c=123456.789\ninit x=1\ndone\n")
    assert x.call(x.core.box, 1) == [("a", "0.07"), ("b", "1e-20"), ("c", "123456.789")], x.call(x.core.box, 1)


def script(folder):
    """File > Do script, with prompts and Esc (XPP's own example)."""
    with open(os.path.join(ODES, "lorenz.xps")) as f, open(os.path.join(folder, "l.xps"), "w") as g:
        g.write(f.read())
    x = Xpp(folder, read("lorenz.ode"), options=["-script", "l.xps", "-nopause"])
    for _ in range(600):
        time.sleep(.05)
        t = x.call(x.core.browser_column, 0)
        # it ends with Lyapunov exponents and Esc, from the Numerics menu
        if t and t[-1] > 99 and x.call(x.core.menu)[0] == 0 and x.core.idle_event.is_set():
            return
    raise AssertionError("the script did not finish")


def close_window(folder):
    """Closing the torus window must not leave XPP waiting for ever."""
    x = Xpp(folder, "x'=1\ny'=1\ndone\n")
    before = set(x.core.children(1))
    x.ui.menus["Torus"] = "c"
    x.core.press("a", "c")
    for _ in range(100):
        new = [w for w in set(x.core.children(1)) - before if x.core.info(w).mapped]
        if new and x.core.waiting_input:
            break
        x.core.idle_event.wait(.05)
    assert x.core.push_close(new[0])
    x.idle(10)


# ---- AUTO ------------------------------------------------------------------
def many_labels(folder):
    """More than 9999 labels: a crash at label 10000, and restarts that did
    not find their point."""
    x = morris_lecar(folder, Nmax=10050, NPr=1, Ds=.0001, Dsmax=.0001, Dsmin=1e-6)
    assert x.run(Start="s")["points"] == 10050
    assert x.call(x.lib.xpp_auto_grab, 10020)
    x.numerics(Nmax=20)
    assert x.run()["points"] == 10070


def internal_error(folder):
    """AUTO allows at most Ncol=7 and used to end the program."""
    x = morris_lecar(folder)
    n = x.run(Start="s")["points"]
    x.grab("HB")
    x.numerics(Ncol=9)
    s = x.run(Hopf_Pt="p")
    assert s["kind"] == 3 and n <= s["points"] <= n + 1, s
    x.numerics(Ncol=4)
    assert x.run(Hopf_Pt="p")["points"] > n


def snic(folder):
    """The orbits end at a SNIC: AUTO says so instead of only MX."""
    x = morris_lecar(folder)
    x.run(Start="s")
    fold = x.labels("LP")[0][2]
    x.grab("HB")
    s = x.run(Hopf_Pt="p")
    assert s["infinite"] and s["end"].startswith("SNIC"), s
    close(s["labels"][-1][5], fold, 1e-5)


def homoclinic(folder):
    """The orbits end at a homoclinic orbit, which is followed from there in
    two parameters, both ways."""
    x = Xpp(folder, HOMOCLINIC)
    x.open_auto(Xmin=0, Xmax=.2, Ymin=-1, Ymax=2)
    x.keys("i", "g")
    x.keys("i", "l")
    x.numerics(Ntst=60, Nmax=300, NPr=1000, Ds=.002, Dsmax=.01, Par_Min=0, Par_Max=.2)
    x.run(Start="s")
    close(x.labels("HB")[0][2], .05, 1e-6)
    x.grab("HB")
    x.numerics(Dsmin=1e-5, Dsmax=.05)
    s = x.run(Hopf_Pt="p")
    assert s["infinite"] and s["end"].startswith("HOM"), s
    assert s["labels"][-1][7] < 1000, "went on to a useless period"
    x.numerics(Dsmax=.02, Nmax=60)
    assert x.call(x.lib.xpp_auto_homoclinic, 1)
    x.idle()
    for way in range(2):
        sig, a = x.labels()[-1][2:]
        assert abs(a - .05) > .02, "hardly moved"
        close(sig, 7 * a / 6, 2e-3 * (1 + abs(a)))
        if way == 0:
            assert x.call(x.lib.xpp_auto_reverse)
            x.idle()


def _mx(folder, ode, **numerics):
    x = Xpp(folder, ode)
    x.keys("i", "g")
    x.keys("i", "l")
    x.open_auto(Xmin=-1, Xmax=2, Ymin=-3, Ymax=3)
    settings = dict(Nmax=200, Ds=.05, Dsmax=.2, Dsmin=1e-3, Par_Min=-1.5, Par_Max=2)
    settings.update(numerics)
    x.numerics(**settings)
    s = x.run(Start="s")
    assert s["kind"] == 1, s
    n = s["points"]
    helps = {what: verdict for _, _, verdict, _, what in x.call(x.core.auto_diagnose)}
    assert x.state()["points"] == n, "the trials changed the diagram"
    assert x.state()["text"] == s["text"]
    return x, s["text"], helps


def mx_tolerance(folder):
    """Tolerances that rounding errors do not allow."""
    x, text, helps = _mx(folder, "x'=a+x-x^3+.1*sin(40*x)\npar a=-1\ninit x=-1.3\n@ total=50\ndone\n",
                         EPSL="1e-17", EPSU="1e-17", ITNW=5)
    assert "loosen EPSL and EPSU" in text, text
    good = [w for w, v in helps.items() if v == 1]
    assert len(good) == 1 and good[0].startswith("EPSL"), helps
    # go on with it
    n = x.state()["points"]
    k = [r[0] for r in x.call(x.core.auto_diagnose) if r[2] == 1][0]
    assert x.call(x.lib.xpp_auto_remedy, k)
    x.idle()
    assert x.state()["points"] > n + 50


def mx_nan(folder):
    """The step size became NaN and AUTO tried for ever."""
    _, text, helps = _mx(folder, "x'=log(a)-x\npar a=1\ninit x=0\n@ total=50\ndone\n", Ds=-.05)
    assert "not a number" in text, text
    assert not any(v == 1 for v in helps.values()), helps


def mx_jump(folder):
    """The branch ends at a jump.  Turning round is not getting past it."""
    _, text, helps = _mx(folder, "x'=a-x-2*heav(x-1)\npar a=0\ninit x=0\n@ total=50\ndone\n")
    assert "jump" in text, text
    assert not any(v == 1 for v in helps.values()), helps


def mx_start(folder):
    """The run does not start at an equilibrium."""
    _, text, _ = _mx(folder, "x'=-(1+a^2)*(x^2+1)\npar a=0\ninit x=1\n@ total=.1\ndone\n")
    assert "first step" in text and "Sing pts" in text, text


def undo_and_files(folder):
    x = morris_lecar(folder)
    x.run(Start="s")
    first = x.state()
    x.grab("HB")
    x.run(Hopf_Pt="p")
    assert x.state()["points"] > first["points"]
    assert x.call(x.lib.xpp_auto_undo)
    assert x.state()["labels"] == first["labels"]
    # after undo, AUTO still finds its restart points
    x.grab("HB")
    s = x.run(Hopf_Pt="p")
    assert s["points"] > first["points"]
    # save, spoil, load
    name = os.path.join(folder, "d.auto").encode()
    assert x.call(x.lib.xpp_auto_save, name)
    with open(name, "rb") as f:
        data = f.read()
    with open(name + b".cut", "wb") as f:
        f.write(data[:len(data) // 3])
    x.call(x.lib.xpp_auto_load, name + b".cut")      # must not hang
    assert x.call(x.lib.xpp_auto_load, name)
    assert x.state()["labels"] == s["labels"]


if __name__ == "__main__":
    try:
        globals()[sys.argv[1]](sys.argv[2])
    except BaseException:
        traceback.print_exc()
        driver.finish(False)
    driver.finish()
