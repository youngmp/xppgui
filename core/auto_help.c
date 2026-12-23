/*
 * auto_help.c -- help around AUTO, which upstream XPP does not have:
 *
 *   - why a branch ended in MX (no convergence), from a record of the Newton
 *     iterations of the step that failed;
 *   - a test of which numerics setting gets past an MX point: each candidate
 *     runs a few steps from there, and everything it changed is put back;
 *   - a branch of periodic orbits stops when its period grows without bound
 *     (homoclinic orbit or SNIC) instead of running on to huge periods, where
 *     the numbers mean nothing and the run ends in MX;
 *   - from such an end point, two-parameter continuation of the homoclinic
 *     orbit in one step;
 *   - an internal error of AUTO ends the run, not the program;
 *   - the diagram can be saved and loaded without a file dialog, which the
 *     host uses to keep a copy after every run;
 *   - the last run can be undone, or continued the other way; and the labelled
 *     points can be listed and grabbed directly.
 *
 * build_core.py puts the calls to ah_*() and xpp_run_auto() into AUTO's
 * sources.  The xpp_auto_*() functions are for the host; call them only while
 * XPP is idle.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <stdarg.h>
#include <setjmp.h>
#include "auto_f2c.h"
#include "auto_c.h"
#include "auto_nox.h"
#include "diagram.h"
#include "autlim.h"
#include "xAuto.h"
#include "xpp_host.h"

extern BIFUR Auto;
extern ADVAUTO aauto;
extern XAUTO xAuto;
extern GRABPT grabpt;
extern DIAGRAM *bifd, *CUR_DIAGRAM;
extern int NBifs, NODE, AutoTwoParam, HomoFlag, NAutoPar, AutoPar[8], Auto_index_to_array[8], tfBell;
extern int fp8_is_open, DiagFlag;
extern double constants[], last_ic[];
extern char upar_names[MAXPAR][11], uvar_names[MAXODE][12];
extern char this_auto_file[];
extern FILE *fp3, *fp7, *fp8, *fp9;

int plintf(char *fmt, ...);
int go_go_auto(void);
void evaluate_derived(void);
void redo_all_fun_tables(void);
void redraw_params(void);
void redraw_ics(void);
void auto_clear_grab(void);
void auto_start_at_homoclinic(void);
void load_auto_orbitx(int ibr, int flag, int lab, double per);
void save_auto_numerics(FILE *fp);
void save_auto_graph(FILE *fp);
void load_auto_numerics(FILE *fp);
void load_auto_graph(FILE *fp);
void save_q_file(FILE *fp);
void make_q_file(FILE *fp);
int yes_reset_auto(void);
const char *branch_end_note(int lab);
int auto_goto_point(int kind, const char *symb, int n, int label, int branch, char *err, int errsize);
static void auto_files(const char *from, const char *to);

/* ---- the Newton iterations of the current step ------------------------ */
#define MAXTRY 40           /* attempts (step sizes) kept per step */
#define MAXIT 60
typedef struct {
  double ds;
  int nit;
  double erl[MAXIT], eru[MAXIT];   /* relative change: parameters, solution */
} TRY;
static TRY tries[MAXTRY];
static int ntries, try_ntot = -1, locating;

/* what the host shows */
enum { AH_NONE = 0, AH_MX = 1, AH_PERIOD = 2, AH_STOPPED = 3 };
static int ah_kind, ah_serial, ah_infinite, ah_lab, ah_ibr;
static char ah_text[1600];
int ah_quiet = 0;            /* a trial run: no reports, no classification */
int ah_user_stop = 0;        /* Esc or ABORT was pressed */

/* a new attempt at the point after `ntot`, with step ds */
void ah_try(int ntot, double ds)
{
  if (ntot != try_ntot) { ntries = 0; try_ntot = ntot; }
  if (ntries == MAXTRY) { memmove(tries + 1, tries + 2, (MAXTRY - 2) * sizeof(TRY)); ntries--; }
  tries[ntries].ds = ds;
  tries[ntries].nit = 0;
  ntries++;
}
void ah_iter(double erl, double eru)
{
  TRY *t;
  if (ntries == 0) return;
  t = &tries[ntries - 1];
  if (t->nit < MAXIT) { t->erl[t->nit] = erl; t->eru[t->nit] = eru; t->nit++; }
}
void ah_locate(int on) { locating = on; }

/* ---- a period that grows without bound -------------------------------- */
typedef struct { double par, per; } PT;
static PT *hist;
static double *sizes;        /* max-min of every variable, per point */
static int nhist, caphist, hist_ibr;
static double hist_range;

/* One accepted point of a branch of periodic orbits.  Returns 1 when the
   period has doubled again although neither the parameter nor the shape of
   the orbit has changed: the branch has arrived at its end. */
int ah_period(iap_type *iap, rap_type *rap, integer *ndxloc, doublereal *ups, double par, double per)
{
  static int enabled = -1;
  int i, k, n = NODE;
  double tmin, scale;
  if (enabled < 0) { const char *e = getenv("XPPGUI_NOPERIODSTOP"); enabled = !(e && *e && *e != '0'); }
  if (iap->ntot <= 1 || hist_ibr != (int)iap->ibr) { nhist = 0; hist_ibr = (int)iap->ibr; }
  hist_range = fabs(rap->rl1 - rap->rl0);
  if (nhist >= caphist) {
    int c = caphist ? 2 * caphist : 512;
    PT *h = (PT *)realloc(hist, c * sizeof(PT));
    double *s;
    if (!h) return 0;
    hist = h;
    s = (double *)realloc(sizes, (size_t)c * n * sizeof(double));
    if (!s) return 0;
    sizes = s; caphist = c;
  }
  hist[nhist].par = par; hist[nhist].per = per;
  for (i = 0; i < n; i++) {
    integer j = i + 1;
    sizes[(size_t)nhist * n + i] = rmxups(iap, ndxloc, &j, ups) - rmnups(iap, ndxloc, &j, ups);
  }
  nhist++;
  if (!enabled || nhist < 6 || !isfinite(per)) return 0;
  for (k = nhist - 3; k < nhist; k++) if (hist[k].per <= hist[k - 1].per) return 0;
  tmin = per;
  for (k = 0; k < nhist; k++) if (hist[k].per < tmin) tmin = hist[k].per;
  if (per < 4 * tmin) return 0;
  for (k = nhist - 1; k > 0 && hist[k].per > per / 2; k--) ;
  if (hist[k].per > per / 2) return 0;
  scale = hist_range > fabs(par) ? hist_range : fabs(par);
  if (fabs(par - hist[k].par) > 1e-7 * scale) return 0;
  for (i = 0; i < n; i++) {
    double a = sizes[(size_t)(nhist - 1) * n + i], b = sizes[(size_t)k * n + i];
    if (fabs(a - b) > 1e-3 * a) return 0;
  }
  ah_infinite = 1;
  return 1;
}

/* the period grows while neither the parameter nor the size of the orbit
   moves much (weaker than above).  In a canard explosion the parameter
   stands still too, but the size of the orbit changes. */
static int period_diverging(void)
{
  int k, i;
  double tmin, per, par;
  if (nhist < 4 || Auto.ips != 2 || AutoTwoParam) return 0;
  per = hist[nhist - 1].per; par = hist[nhist - 1].par;
  tmin = per;
  for (k = 0; k < nhist; k++) if (hist[k].per < tmin) tmin = hist[k].per;
  if (per < 5 * tmin) return 0;
  for (k = nhist - 1; k > 0 && hist[k].per > per / 2; k--) ;
  if (hist[k].per > per / 2) return 0;
  for (i = 0; i < NODE; i++) {
    double a = sizes[(size_t)(nhist - 1) * NODE + i], b = sizes[(size_t)k * NODE + i];
    if (fabs(a - b) > 0.02 * a) return 0;
  }
  return fabs(par - hist[k].par) < 1e-3 * (hist_range > 0 ? hist_range : 1);
}

/* ---- the report on an MX point ---------------------------------------- */
static void add(const char *fmt, ...)
{
  size_t n = strlen(ah_text);
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(ah_text + n, sizeof ah_text - n, fmt, ap);
  va_end(ap);
}

static double worst(const TRY *t, int i)
{
  double a = t->erl[i] / xAuto.epsl, b = t->eru[i] / xAuto.epsu;
  if (!isfinite(a) || !isfinite(b)) return INFINITY;
  return a > b ? a : b;
}

static BIFUR run_auto;       /* the settings of the last run */

static void report_mx(const DIAGRAM *d)
{
  int bvp = Auto.ips == 2 || Auto.ips == 4 || Auto.ips == 9;
  const TRY *t = ntries ? &tries[ntries - 1] : NULL;
  const char *pname = upar_names[AutoPar[Auto.icp1]];
  int i, bad = 0;
  double e, q;

  add("MX at label %d: AUTO found no next point after %s=%.7g on branch %d.\n",
      d->lab, pname, d->par[d->icp1], abs(d->ibr));
  if (!t || t->nit == 0) {
    add("It failed while switching to the new branch. Try a smaller Ds, or Ds with the other sign.");
    return;
  }
  for (i = 0; i < t->nit; i++) if (!isfinite(worst(t, i))) bad = 1;
  e = worst(t, t->nit - 1);
  q = t->nit > 1 ? e / worst(t, t->nit - 2) : 1;

  if (bad) {
    add("The equations gave a value that is not a number there (division by zero, or the log or "
        "square root of a negative number). No numerics setting helps: look at the formulas near this point.");
    return;
  }
  if (period_diverging()) {
    ah_infinite = 1;
    add("The period has grown to %.4g while %s stands still: the branch ends at an orbit of infinite "
        "period (homoclinic, or a SNIC). This is a real end, not a numerical problem.",
        hist[nhist - 1].per, pname);
    return;
  }
  if (locating)
    add("It failed while homing in on a special point. ");
  if (xAuto.iads == 0)
    add("The step size is fixed (IADS=0), so AUTO could not try a smaller step. Set IADS to 1.\n");
  else
    add("Steps tried: %.3g down to %.3g (Dsmin is %.3g). ", tries[0].ds, t->ds, xAuto.dsmin);
  add("In the last one the error after %d Newton iterations was %.2g in the parameters (EPSL %.2g) "
      "and %.2g in the solution (EPSU %.2g).\n", t->nit, t->erl[t->nit - 1], xAuto.epsl,
      t->eru[t->nit - 1], xAuto.epsu);

  if (q < 0.5 && t->nit >= xAuto.itnw)
    add("The iterations were still converging: allow more of them (ITNW %d, NWTN %d).",
        2 * xAuto.itnw + 6, 2 * xAuto.nwtn + 2);
  else if (e < 100 && q > 0.3 && q < 3)
    add("The error stopped shrinking just above the tolerance: loosen EPSL and EPSU to about %.0e%s.",
        3 * e * (xAuto.epsu > xAuto.epsl ? xAuto.epsu : xAuto.epsl),
        bvp ? ", or use a finer mesh (larger Ntst)" : "");
  else if (abs(d->ntot) <= 2)               /* the MX point repeats the one before */
    add("It failed on the first step, so the starting point is probably not accurate enough. %s",
        run_auto.irs ? "Try a smaller Ds." : bvp ?
        "Start from an orbit that has settled, with Total set to exactly one period (Initialconds, Periodic does both)." :
        "Start from an equilibrium: use Sing pts, Go, and import it.");
  else if (xAuto.iads && xAuto.dsmin > 1e-7 && ntries > 1 &&
           worst(t, 0) < 0.7 * worst(&tries[ntries - 2], 0))
    add("Smaller steps were bringing it closer: lower Dsmin to about %.0e%s.", xAuto.dsmin / 1000,
        bvp ? "; if that does not help, raise Ntst" : "");
  else
    add("Smaller steps did not help. %sOtherwise the branch may really end here: the right-hand "
        "side may have a jump or a corner (heav, if, abs, max, a table).",
        bvp ? "The orbit may have become too sharp for the mesh: raise Ntst. " : "");
  add("\nXPP's integration method plays no part in this: AUTO has its own solver, set in Numerics.");
}

static DIAGRAM *last_point(void)
{
  DIAGRAM *d = bifd;
  while (d && d->next) d = d->next;
  return d;
}

/* ---- running AUTO ------------------------------------------------------ */
static jmp_buf stop_jmp;
static int can_stop = 0;

/* instead of exit() in AUTO's sources */
void ah_stop(void)
{
  if (can_stop) longjmp(stop_jmp, 1);
  xpp_exit(1);
}

/* The diagram before the last run: the index of its last point, or -1 if it
   was empty, or NO_UNDO.  AUTO's files from then have the extension .undo. */
#define NO_UNDO (-2)
static int undo_index = NO_UNDO;

int xpp_run_auto(void)
{
  int r = 0;
  int before = NBifs;
  DIAGRAM *d;
  if (!ah_quiet) {
    undo_index = DiagFlag ? NBifs - 1 : -1;
    if (undo_index >= 0) auto_files("", ".undo");
    run_auto = Auto;
  }
  ntries = 0; try_ntot = -1; nhist = 0; locating = 0;
  if (!ah_quiet) { ah_kind = AH_NONE; ah_infinite = 0; ah_text[0] = 0; ah_serial++; }
  fp3 = fp7 = fp9 = NULL;
  if (setjmp(stop_jmp) == 0) {
    can_stop = 1;
    r = go_go_auto();
    can_stop = 0;
  } else {
    can_stop = 0;
    if (fp3) fclose(fp3);
    if (fp7) fclose(fp7);
    if (fp9) fclose(fp9);
    if (!ah_quiet) {
      ah_kind = AH_STOPPED;
      add("AUTO stopped because of an error; the last lines in the console say which. "
          "The diagram up to here is kept.");
      plintf("%s\n", ah_text);
    }
    return 0;
  }
  if (ah_quiet) return r;
  d = last_point();
  if (NBifs == before || !d) return r;
  ah_lab = d->lab; ah_ibr = d->ibr;
  if (d->itp % 10 == -9) {
    ah_kind = AH_MX;
    report_mx(d);
  } else if (ah_infinite) {
    ah_kind = AH_PERIOD;
    add("Stopped at label %d: the period has grown to %.4g while %s=%.9g and the shape of the orbit no "
        "longer change. The branch ends at an orbit of infinite period. (Extend goes on regardless.)",
        d->lab, d->per, upar_names[AutoPar[Auto.icp1]], d->par[d->icp1]);
  }
  if (ah_text[0]) plintf("\n%s\n\n", ah_text);
  return r;
}

/* branchend.c has recognised the end of the run as a homoclinic orbit or a
   SNIC.  That explains the end, also if the run stopped for another reason. */
int ah_end_found(void)
{
  DIAGRAM *d = last_point();
  int mx = ah_kind == AH_MX;
  if (!d || ah_infinite || d->ibr >= 0) return 1;
  ah_infinite = 1;
  ah_kind = AH_PERIOD;
  ah_text[0] = 0;
  add("%s at label %d: the period was growing without bound (%.4g) at %s=%.9g. The branch ends at an orbit of "
      "infinite period%s.", mx ? "MX" : "Stopped", d->lab, d->per, upar_names[AutoPar[Auto.icp1]],
      d->par[d->icp1], mx ? "; this is a real end, not a numerical problem" : " near here");
  return 1;
}

/* ---- which setting gets past an MX point? ------------------------------ */
typedef struct {
  double ntst, dsmin, eps;   /* factors */
  int itnw;                  /* 1: more Newton iterations */
  int bvp;                   /* only for orbits and boundary value problems */
} REMEDY;
static const REMEDY remedies[] = {
  {1, 1, 1, 0, 0}, {1, 1e-3, 1, 0, 0}, {2, 1, 1, 0, 1}, {4, 1, 1, 0, 1}, {1, 1, 1, 1, 0},
  {1, 1, 100, 0, 0}, {1, 1, 1e-3, 0, 0}, {1, 1e-3, 1, 1, 0}, {4, 1e-3, 1, 1, 1}, {8, 1e-5, 1, 1, 1} };
#define NREMEDY ((int)(sizeof remedies / sizeof remedies[0]))
/* enough for the step size to grow back from a small Dsmin */
#define TRIAL_STEPS(bvp) ((bvp) ? 25 : 60)

static int is_bvp(void) { return Auto.ips == 2 || Auto.ips == 4 || Auto.ips == 9; }

static void apply_remedy(const REMEDY *r)
{
  Auto.ntst = (int)(Auto.ntst * r->ntst);
  Auto.dsmin *= r->dsmin;
  Auto.epsl *= r->eps; Auto.epsu *= r->eps; Auto.epss *= r->eps;
  if (r->itnw) { aauto.itnw = 2 * aauto.itnw + 6; aauto.nwtn = 2 * aauto.nwtn + 2; }
}

static void name_remedy(int k, char *s, size_t n)
{
  const REMEDY *r = &remedies[k];
  BIFUR a = Auto; ADVAUTO b = aauto;
  size_t m = 0;
  s[0] = 0;
  apply_remedy(r);
  if (k == 0) snprintf(s, n, "nothing changed, just Extend");
#define PART(cond, ...) if (cond) { m += snprintf(s + m, n - m, m ? ", " : ""); m += snprintf(s + m, n - m, __VA_ARGS__); }
  PART(r->ntst != 1, "Ntst %d", Auto.ntst)
  PART(r->dsmin != 1, "Dsmin %.3g", Auto.dsmin)
  PART(r->eps != 1, "EPSL, EPSU, EPSS %.3g", Auto.epsu)
  PART(r->itnw, "ITNW %d, NWTN %d", aauto.itnw, aauto.nwtn)
#undef PART
  Auto = a; aauto = b;
}

static void drop_after(DIAGRAM *keep)
{
  DIAGRAM *d = keep->next, *n;
  keep->next = NULL;
  for (; d; d = n) {
    n = d->next;
    free(d->uhi); free(d->ulo); free(d->u0); free(d->ubar); free(d->evr); free(d->evi);
    free(d);
  }
  NBifs = keep->index + 1;
  CUR_DIAGRAM = NULL;
  ah_diagram_changed();
}

static void auto_files(const char *from, const char *to)
{
  static const char *ext[] = {".b", ".d", ".s"};
  char a[512], b[512];
  int i;
  for (i = 0; i < 3; i++) {
    snprintf(a, sizeof a, "%s%s%s", this_auto_file, ext[i], from);
    snprintf(b, sizeof b, "%s%s%s", this_auto_file, ext[i], to);
    copyf(a, b);
  }
}

/* continue from the point where the last run failed */
static void extend_from(const DIAGRAM *d)
{
  Auto.irs = d->lab;
  Auto.itp = d->itp;
  if (Auto.isw == -1) Auto.isw = 1;       /* already on the new branch */
  do_auto(1, 1, Auto.itp);                /* restart from the file, append */
}

/* how far the branch got: the largest change of the parameter, the period or
   a variable, relative to its size */
static double advance(const DIAGRAM *a, const DIAGRAM *b)
{
  double m = fabs(b->par[a->icp1] - a->par[a->icp1]) / (1 + fabs(a->par[a->icp1])), e;
  int i;
  if (a->per > 0 && (e = fabs(b->per - a->per) / (1 + a->per)) > m) m = e;
  for (i = 0; i < NODE; i++) {
    e = fabs(b->uhi[i] - a->uhi[i]) / (1 + fabs(a->uhi[i]));
    if (e > m) m = e;
    e = fabs(b->ulo[i] - a->ulo[i]) / (1 + fabs(a->ulo[i]));
    if (e > m) m = e;
  }
  return m;
}

/* coordinate k of a point: parameter, period, then the highs and lows */
static double coord(const DIAGRAM *d, int k)
{
  if (k == 0) return d->par[d->icp1];
  if (k == 1) return d->per;
  k -= 2;
  return k < NODE ? d->uhi[k] : d->ulo[k - NODE];
}

/* Is p on the part of the branch before mx? */
static int on_old_part(const DIAGRAM *p, const DIAGRAM *mx)
{
  const DIAGRAM *a, *b = mx;
  int k, nc = 2 + 2 * NODE;
  for (a = mx->prev; a && a->ibr == mx->ibr; b = a, a = a->prev) {
    double num = 0, den = 0, t, far = 0;
    for (k = 0; k < nc; k++) {
      double s = 1 + fabs(coord(a, k)), v = (coord(b, k) - coord(a, k)) / s;
      num += v * (coord(p, k) - coord(a, k)) / s;
      den += v * v;
    }
    t = den > 0 ? num / den : 0;
    if (t < 0) t = 0;
    if (t > 1) t = 1;
    for (k = 0; k < nc; k++) {
      double c = coord(a, k) + t * (coord(b, k) - coord(a, k)), s = 1 + fabs(c);
      double e = fabs(coord(p, k) - c) / s;
      if (e > far) far = e;
    }
    if (far < 0.05 * sqrt(den) + 1e-6) return 1;
  }
  return 0;
}

/* Did the points after mx only go back along the branch? */
static int retraced(const DIAGRAM *mx, double step)
{
  const DIAGRAM *p;
  for (p = mx->next; p; p = p->next)
    if (advance(mx, p) > step && on_old_part(p, mx)) return 1;
  return 0;
}

/* Tries every remedy; writes one line per remedy to out: number, steps
   made, verdict (0 failed again, 1 got past the point, 2 did not fail but
   hardly moved, 3 only went back along the branch), parameter value reached, description (tab separated).
   Returns the number of lines, or -1 if there is no MX point to work on.
   Esc or ABORT ends the trials. */
XPP_API int xpp_auto_diagnose(char *out, int max)
{
  DIAGRAM *mx = last_point(), *d;
  BIFUR a = Auto; ADVAUTO b = aauto;
  double saved[8], ic[NAUTO];
  int i, k, n = 0, steps, ok, bell = tfBell, nmax = TRIAL_STEPS(is_bvp());
  double first = ntries ? fabs(tries[0].ds) : 0;   /* the step that failed */
  if (!(first < 1e-2)) first = 1e-2;
  size_t m = 0;
  double reached;
  char what[200];
  out[0] = 0;
  if (!mx || mx->lab == 0 || mx->itp % 10 != -9) return -1;
  for (i = 0; i < NAutoPar && i < 8; i++) saved[i] = constants[Auto_index_to_array[i]];
  for (i = 0; i < NODE; i++) ic[i] = last_ic[i];
  auto_files("", ".keep");
  ah_quiet = 1; tfBell = 0; ah_user_stop = 0;
  for (k = 0; k < NREMEDY; k++) {
    if (remedies[k].bvp && !is_bvp()) continue;
    name_remedy(k, what, sizeof what);
    plintf("--- trying: %s\n", what);
    apply_remedy(&remedies[k]);
    Auto.nmx = nmax + 1;
    extend_from(mx);
    d = last_point();
    steps = (NBifs - 1) - mx->index - 1;
    ok = d != mx && d->itp % 10 != -9;
    if (!ok && steps > 0) steps--;
    if (ok && retraced(mx, first)) ok = 3;
    else if (ok && advance(mx, d) < first) ok = 2;
    reached = d->par[mx->icp1];
    drop_after(mx);
    auto_files(".keep", "");
    Auto = a; aauto = b;
    for (i = 0; i < NAutoPar && i < 8; i++) constants[Auto_index_to_array[i]] = saved[i];
    if (ah_user_stop) break;
    m += snprintf(out + m, m < (size_t)max ? max - m : 0, "%d\t%d\t%d\t%.8g\t%s\n", k, steps, ok, reached, what);
    n++;
    if (k == 0 && ok == 1) break;        /* nothing needs to be changed */
  }
  ah_quiet = 0; tfBell = bell;
  for (i = 0; i < NODE; i++) last_ic[i] = ic[i];
  evaluate_derived();
  redo_all_fun_tables();
  if (Auto.exist) redraw_diagram();
  redraw_params(); redraw_ics();
  return n;
}

/* set remedy k and go on from the MX point */
XPP_API int xpp_auto_remedy(int k)
{
  DIAGRAM *mx = last_point();
  if (k < 0 || k >= NREMEDY || !mx || mx->lab == 0 || mx->itp % 10 != -9) return 0;
  apply_remedy(&remedies[k]);
  extend_from(mx);
  return 1;
}

/* ---- undo, the other direction, labelled points ------------------------- */
static DIAGRAM *point(int index)
{
  DIAGRAM *d = bifd;
  while (d && d->index != index) d = d->next;
  return d;
}

/* 1 if the last run can be undone */
XPP_API int xpp_auto_can_undo(void)
{ return DiagFlag && undo_index != NO_UNDO && undo_index < NBifs - 1; }

XPP_API int xpp_auto_undo(void)
{
  DIAGRAM *d;
  if (!xpp_auto_can_undo()) return 0;
  if (undo_index < 0) yes_reset_auto();
  else {
    if (!(d = point(undo_index))) return 0;
    drop_after(d);
    auto_files(".undo", "");
  }
  undo_index = NO_UNDO;
  ah_kind = AH_NONE; ah_infinite = 0; ah_text[0] = 0; ah_serial++;
  auto_clear_grab();
  if (Auto.exist) redraw_diagram();
  return 1;
}

/* where the last run started, if AUTO can start there again */
static DIAGRAM *run_start(void)
{
  DIAGRAM *d;
  if (!xpp_auto_can_undo()) return NULL;
  d = undo_index < 0 ? bifd : point(undo_index + 1);
  return d && d->lab > 0 ? d : NULL;      /* no label: orbits from a Hopf point */
}
XPP_API int xpp_auto_can_reverse(void) { return run_start() != NULL; }

/* the last run again, from its first point in the other direction */
XPP_API int xpp_auto_reverse(void)
{
  DIAGRAM *d = run_start();
  if (!d) return 0;
  {
    double ds = run_auto.ds, now = Auto.ds;
    Auto.ips = run_auto.ips; Auto.ilp = run_auto.ilp; Auto.isp = run_auto.isp;
    Auto.isw = run_auto.isw; Auto.nfpar = run_auto.nfpar;
    Auto.icp1 = run_auto.icp1; Auto.icp2 = run_auto.icp2;
    Auto.ds = -ds;
    extend_from(d);
    Auto.ds = now;
  }
  return 1;
}

typedef struct { int branch, point, type, label, stable; double par, par2, per, value; } xpp_auto_label;
/* the labelled points, except the plain ones written every NPr steps */
XPP_API int xpp_auto_labels(xpp_auto_label *out, int max)
{
  DIAGRAM *d;
  int n = 0;
  for (d = DiagFlag ? bifd : NULL; d; d = d->next) {
    int t = d->itp % 10;
    if (d->lab == 0 || t == 4 || t == 0) continue;
    if (n < max) {
      out[n].branch = abs(d->ibr); out[n].point = abs(d->ntot); out[n].type = t; out[n].label = d->lab;
      out[n].stable = d->ntot < 0; out[n].par = d->par[d->icp1];
      out[n].par2 = d->flag2 ? d->par[d->icp2] : NAN;
      out[n].per = d->ibr < 0 || d->per > 0 ? d->per : 0; out[n].value = d->uhi[Auto.var];
    }
    n++;
  }
  return n;
}

XPP_API int xpp_auto_grab(int label)
{
  char err[200];
  return auto_goto_point(1, "", 1, label, 0, err, sizeof err) == 0;
}

/* ---- homoclinic orbits in two parameters -------------------------------- */
/* From the end of a branch whose period diverges at a homoclinic orbit
   (marked HOM? by branchend.c): follow that orbit in the branch's parameter
   and AUTO parameter `second` (0-7).  What Import orbit, Clear grab, Axes,
   Two par and Run, Homoclinic do one by one. */
XPP_API int xpp_auto_homoclinic(int second)
{
  DIAGRAM *d, *end = NULL;
  int i;
  for (d = bifd; d; d = d->next)
    if (d->ibr < 0 && d->lab > 0) {
      const char *s = branch_end_note(d->lab);
      if (s && strncmp(s, "HOM", 3) == 0) end = d;
    }
  if (!end || second < 0 || second >= NAutoPar || second == end->icp1) return 0;
  for (i = 0; i < NAutoPar && i < 8; i++) constants[Auto_index_to_array[i]] = end->par[i];
  evaluate_derived();
  redo_all_fun_tables();
  Auto.ips = 2;                          /* load_auto_orbitx looks at this */
  load_auto_orbitx(end->ibr, 1, end->lab, end->per);
  auto_clear_grab();
  Auto.icp1 = end->icp1; Auto.icp2 = second;
  if (Auto.plot != 4) {                  /* 4: two parameters */
    double p = end->par[Auto.icp1], q = end->par[second];
    double w = fabs(q) > 0 ? 2 * fabs(q) : 1;
    Auto.plot = 4;
    if (p < Auto.xmin || p > Auto.xmax) { Auto.xmin = Auto.rl0; Auto.xmax = Auto.rl1; }
    Auto.ymin = q - w; Auto.ymax = q + w;
    redraw_diagram();
  }
  HomoFlag = 1;
  auto_start_at_homoclinic();
  return 1;
}

/* where AUTO keeps its files: $HOME, unless the host names a folder.  Two XPP
   windows sharing one would overwrite each other's files. */
static char auto_dir[160];
XPP_API void xpp_auto_set_dir(const char *dir)
{ if (strlen(dir) < sizeof auto_dir) strcpy(auto_dir, dir); }
char *ah_auto_dir(void) { return auto_dir[0] ? auto_dir : getenv("HOME"); }

/* limits of AUTO's parameter array (NPARX) for equilibria kept in it */
int ah_homoclinic_fits(void) { return NODE * (HomoFlag == 2 ? 2 : 1) + 11 < NPARX; }

/* ---- for the host ------------------------------------------------------- */
/* the outcome of the last run: kind (0 none, 1 MX, 2 infinite period,
   3 stopped by an error), its report, and SNIC/HOM? if branchend.c says so */
XPP_API int xpp_auto_outcome(int *serial, int *infinite, const char **text, const char **end)
{
  const char *s = ah_kind ? branch_end_note(ah_lab) : NULL;
  DIAGRAM *d;
  *serial = ah_serial; *infinite = ah_infinite; *text = ah_text;
  /* a SNIC is noted at the fold, not at the end of the branch */
  for (d = ah_infinite && !s ? bifd : NULL; d; d = d->next) {
    const char *z = d->lab > 0 ? branch_end_note(d->lab) : NULL;
    if (z && strncmp(z, "SNIC", 4) == 0) s = z;
  }
  *end = s ? s : "";
  return ah_kind;
}
XPP_API int xpp_auto_points(void) { return DiagFlag ? NBifs : 0; }
XPP_API int xpp_auto_npar(void) { return NAutoPar; }
XPP_API const char *xpp_auto_parname(int i) { return i >= 0 && i < NAutoPar ? upar_names[AutoPar[i]] : ""; }
XPP_API int xpp_auto_mainpar(void) { return Auto.icp1; }

/* the same file as File, Save diagram */
XPP_API int xpp_auto_save(const char *name)
{
  FILE *fp;
  int ok;
  if (NBifs < 2 || !(fp = fopen(name, "w"))) return 0;
  save_auto_numerics(fp);
  save_auto_graph(fp);
  ok = save_diagram(fp, NODE) == 1;
  if (ok) save_q_file(fp);
  if (fclose(fp) != 0) ok = 0;
  return ok;
}
XPP_API int xpp_auto_load(const char *name)
{
  FILE *fp;
  int ok;
  if (!(fp = fopen(name, "r"))) return 0;
  if (NBifs > 1) yes_reset_auto();
  load_auto_numerics(fp);
  load_auto_graph(fp);
  ok = load_diagram(fp, NODE) == 1;
  if (ok) make_q_file(fp);
  undo_index = NO_UNDO;
  fclose(fp);
  if (ok && Auto.exist) redraw_diagram();
  return ok;
}
