#!/usr/bin/env python3
"""Figures 2 to 4 of the article, drawn from the measurement results.

usage: make_figures.py RESULTS_DIR OUT_DIR
       e.g.  python3 paper/make_figures.py benchmarks/results/paper-2026-12 paper

fig2_tradeoff   compression ratio against compression time on DS-1 and DS-3: the levels of the general-purpose
                compressors, with one thread and without the settings for long windows, of CLP, and of HCCLog, and
                one setting each of LogReducer, LogShrink, LogLite, and Denum
fig3_restore    compression ratio against the processor time of restoration on DS-1
fig4_scaling    compression time and peak memory of HCCLog on prefixes of DS-1, as one piece and in pieces
Each figure is written as .png (600 dpi) and .pdf. A figure whose measurements are not in RESULTS_DIR is skipped.

How to read them. Colour is used for the log compressors only (HCCLog blue, CLP orange, LogReducer and the three
newer ones, which were run on DS-3 but not on DS-1, green); the general-purpose compressors are grey. Tools of one
colour are told apart by the shape of the marker and by a label, so the figures remain readable in black and white. The settings of one compressor are
joined by a line in the order of its levels. A hollow marker means that the archive does not restore the log
byte for byte. Figure 2 and Figure 4 show wall-clock times of whole processes; only zpaq, which was run on DS-1 with
several threads, is drawn there at its processor time, close to the time it would take with one thread. Figure 3
shows processor time (user and system time of the restoring process): the wall-clock time of a fast decoder is the
time the disk needs to take the restored file, which says nothing about the decoder.
"""
import json, glob, math, os, re, sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator, FuncFormatter, MultipleLocator, NullLocator

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from derive_numbers import load, newer_runs, Agg, MIB, NEWER

INK, INK2, GRID, AXIS = '#191919', '#666666', '#e7e7e7', '#c2c2c2'
BLUE, ORANGE, AQUA, GREY = '#257de0', '#f47230', '#00b894', '#8c8c8c'
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 7.5, 'axes.edgecolor': AXIS, 'axes.linewidth': 0.6,
                     'xtick.color': INK2, 'ytick.color': INK2, 'axes.labelcolor': INK2, 'text.color': INK,
                     'pdf.fonttype': 42})
RING = dict(markeredgecolor='white', markeredgewidth=0.9)

LEVEL = re.compile(r'^\d+e?$')            # a plain level: one thread, no long window


def order(param):
    return (int(re.match(r'\d+', param).group()), param.endswith('e'))


FAMILIES = [  # label, marker, test(codec, param), sort key
    ('gzip', 'v', lambda c, p: c == 'gzip' and LEVEL.match(p), order),
    ('bzip2', 'D', lambda c, p: c == 'bzip2' and LEVEL.match(p), order),
    ('Brotli', 'P', lambda c, p: c == 'brotli' and LEVEL.match(p), order),
    ('xz', 's', lambda c, p: c == 'xz' and LEVEL.match(p), order),
    ('Zstandard', '^', lambda c, p: c == 'zstd' and LEVEL.match(p), order),
    ('PPMd', 'o', lambda c, p: c == 'ppmd' or (c == '7z' and p.startswith('ppmd')),
     lambda p: tuple(int(x) for x in re.findall(r'\d+', p))),
    ('zpaq', '*', lambda c, p: c == 'zpaq' and re.match(r'(\d|5\d:f\d+)$', p),       # its methods; 5x: larger blocks
     lambda p: tuple(int(x) for x in re.match(r'(\d)(\d*)', p).groups('') if x)),
]
SIZES = {'zpaq': 8.0}                     # a star needs more room than the other markers
NEWER_MARK = {'logshrink': '^', 'loglite': 's', 'denum': 'D'}
NEWER_LOOK = {'logshrink': dict(ms=9.0, z=4, face='none')}      # LogShrink and Denum lie close together on DS-3: both stay visible


def series(A, d, test, key, x):
    """[(x, ratio, exact)] of one family on dataset d, in the order of its levels."""
    rows = [(key(k[2]), getattr(a, x), a.ratio, a.ok) for k, a in A.items()
            if k[0] == d and a.n and test(k[1], k[2]) and getattr(a, x, None)]
    return [r[1:] for r in sorted(rows)]


def draw(ax, pts, color, marker, lw=1.1, ms=5.0, z=2, face='white'):
    if not pts:
        return
    ax.plot([p[0] for p in pts], [p[1] for p in pts], color=color, linewidth=lw, zorder=z)
    for x, y, exact in pts:
        if exact:
            ax.plot(x, y, color=color, marker=marker, markersize=ms, linestyle='none', zorder=z + 1, **RING)
        else:
            ax.plot(x, y, marker=marker, markersize=ms, linestyle='none', zorder=z + 1, markerfacecolor=face,
                    markeredgecolor=color, markeredgewidth=1.2)


def note(ax, xy, text, dx, dy, ha='left', va='center', weight='normal', color=INK2):
    ax.annotate(text, xy, xytext=(dx, dy), textcoords='offset points', ha=ha, va=va, color=color, fontsize=7,
                fontweight=weight, zorder=6)


def style(ax, xlabel, right=0.30):
    """Logarithmic time axis with ticks at 1, 2, 5 (or 1, 3) times a power of ten while it spans few decades,
    and room on the right (a share of the axis, in decades of the data) for the labels of the curves."""
    ax.set_xscale('log')
    ax.grid(True, which='major', color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    lo, hi = ax.get_xlim()
    decades = math.log10(hi / lo)
    ax.set_xlim(lo, hi * 10 ** (right * decades))
    lo, hi = ax.get_xlim()
    decades = math.log10(hi / lo)
    steps = (1, 2, 5) if decades < 2 else (1, 3) if decades < 3 else (1,)
    ticks = [m * 10.0 ** e for e in range(int(math.floor(math.log10(lo))) - 1, int(math.ceil(math.log10(hi))) + 1)
             for m in steps]
    ax.xaxis.set_major_locator(FixedLocator([t for t in ticks if lo <= t <= hi]))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: '{:,g}'.format(v)))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.tick_params(length=2.5, width=0.6)
    ax.set_xlabel(xlabel)


def panel(ax, A, raw, d, x, lab, title):
    """One ratio-against-time panel. lab: series name -> (index of the point to label, dx, dy, ha)."""
    for name, marker, test, key in FAMILIES:
        pts = series(A, d, test, key, x)
        if name == 'zpaq':                      # with several threads (a large log): drawn at its processor time
            pts = sorted(pts + series(A, d, lambda c, p: c == 'zpaq' and ':mt' in p, key, {'comp_s': 'comp_cpu_s', 'decomp_s': 'decomp_cpu_s'}.get(x, x)),
                         key=lambda p: p[1])
        draw(ax, pts, GREY, marker, ms=SIZES.get(name, 5.0))
        if pts and name in lab:
            i, dx, dy, ha = lab[name]
            note(ax, pts[i][:2], name, dx, dy, ha)
    pts = series(A, d, lambda c, p: c == 'clp', order, x)
    draw(ax, pts, ORANGE, 'o', lw=1.5, ms=5.5, z=3)
    if pts and 'CLP' in lab:
        i, dx, dy, ha = lab['CLP']
        note(ax, pts[i][:2], 'CLP', dx, dy, ha, color=INK)
    runs = [r for k, v in raw.items() if k[0] == d and k[1] == 'logreducer' and not k[2].startswith('best') for r in v]
    if runs:
        a = Agg(runs)
        if a.n and getattr(a, x, None):
            pts = [(getattr(a, x), a.ratio, a.ok)]
            draw(ax, pts, AQUA, 'o', ms=9.0, z=4, face='none')       # around the marker of xz -6, which lies at the same place on DS-1
            if 'LogReducer' in lab:
                i, dx, dy, ha = lab['LogReducer']
                note(ax, pts[0][:2], 'LogReducer', dx, dy, ha, color=INK)
    for tool, name in NEWER:                    # one point each: the setting with the smallest archive (median over the seeds)
        a = min((a for a in map(Agg, newer_runs(raw, d, tool).values()) if a.n and getattr(a, x, None)), key=lambda a: a.size, default=None)
        if a:
            draw(ax, [(getattr(a, x), a.ratio, a.ok)], AQUA, NEWER_MARK[tool], **dict(dict(ms=5.5, z=3), **NEWER_LOOK.get(tool, {})))
            if name in lab:
                i, dx, dy, ha = lab[name]
                note(ax, (getattr(a, x), a.ratio), name, dx, dy, ha, color=INK)
    hz = [(a.__dict__[x], a.ratio, a.ok) for p in ('zstd:3', 'cli', 'zstd:19')
          for a in [A.get((d, 'hcclog3', p))] if a and a.n and a.__dict__.get(x)]
    draw(ax, hz, BLUE, 'o', lw=1.8, ms=6.0, z=4)
    a = A.get((d, 'hcclog3', 'cli'))
    if a and a.n and 'HCCLog' in lab:
        i, dx, dy, ha = lab['HCCLog']
        note(ax, (a.__dict__[x], a.ratio), 'HCCLog\n(default)', dx, dy, ha, weight='bold', color=INK)
    hx = [(a.__dict__[x], a.ratio, a.ok) for p in ('xz:6', 'xz:9')
          for a in [A.get((d, 'hcclog3', p))] if a and a.n and a.__dict__.get(x)]
    draw(ax, hx, BLUE, 's', lw=1.8, ms=5.5, z=4)
    if hx and 'HCCLog xz' in lab:
        i, dx, dy, ha = lab['HCCLog xz']
        note(ax, hx[i][:2], 'HCCLog,\nxz back-end', dx, dy, ha, color=INK)
    ax.set_title(title, loc='left', fontsize=8, color=INK, pad=5)


def legend(fig, y, ncol, newer=()):
    h = [Line2D([], [], color=BLUE, marker='o', linewidth=1.8, markersize=5.5, label='HCCLog (this work)'),
         Line2D([], [], color=ORANGE, marker='o', linewidth=1.5, markersize=5.5, label='CLP'),
         Line2D([], [], color=AQUA, marker='o', linestyle='none', markersize=5.5, markerfacecolor='white',
                markeredgewidth=1.2, label='LogReducer')]
    h += [Line2D([], [], color=AQUA, marker=NEWER_MARK[t], linestyle='none', markersize=5.5, label=n) for t, n in newer]
    h += [Line2D([], [], color=GREY, marker=m, linewidth=1.1, markersize=SIZES.get(n, 5.0), label=n) for n, m, _, _ in FAMILIES]
    h.append(Line2D([], [], color=INK2, marker='o', linestyle='none', markersize=5.5, markerfacecolor='white',
                    markeredgewidth=1.2, label='hollow: restored log differs'))
    fig.legend(handles=h, loc='upper center', ncol=ncol, frameon=False, fontsize=7, labelcolor=INK2,
               bbox_to_anchor=(0.5, y), columnspacing=1.4, handlelength=2.0)


def save(fig, out, name):
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(out, name + '.' + ext), dpi=600, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    print('wrote', name)


def has(A, d):
    return any(k[0] == d and k[1] == 'hcclog3' and a.n for k, a in A.items())


def main():
    res, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    raw, _ = load(res)
    A = {k: Agg(v) for k, v in raw.items()}
    size = lambda d: next(a.in_size for k, a in A.items() if k[0] == d and a.n)
    gb = lambda d: ('%.1f GB' % (size(d) / 1e9)) if size(d) >= 1e9 else ('%.0f MB' % (size(d) / 1e6))

    # ---- Figure 2: ratio against compression time
    todo = [(d, t, lab) for d, t, lab in (
        ('ds1_kaggle', 'DS-1 (online shop, %s)',
         {'gzip': (0, 0, -9, 'center'), 'bzip2': (0, 6, 0, 'left'), 'Brotli': (0, 1, -8, 'center'), 'xz': (-1, 0, 9, 'center'),
          'Zstandard': (-1, 6, 0, 'left'), 'PPMd': (-1, 6, 0, 'left'), 'CLP': (-1, 6, -2, 'left'),
          'LogReducer': (0, -4, 9, 'right'), 'HCCLog': (0, -7, 6, 'right'), 'HCCLog xz': (-1, 7, 0, 'left'),
          'zpaq': (-1, 0, 9, 'center')}),
        ('ds3_nasa_aug95', 'DS-3 (NASA, August 1995, %s)',
         {'gzip': (0, 0, -9, 'center'), 'bzip2': (-1, -5, 5, 'right'), 'Brotli': (-1, 6, 0, 'left'), 'xz': (-1, 6, 3, 'left'),
          'Zstandard': (-1, 0, -10, 'center'), 'PPMd': (0, 0, 9, 'center'), 'CLP': (0, 6, -2, 'left'),
          'LogReducer': (0, 3, 9, 'left'), 'HCCLog': (0, -7, 6, 'right'), 'HCCLog xz': (-1, 7, 0, 'left'),
          'zpaq': (-1, 0, 9, 'center'), 'LogShrink': (0, 7, 0, 'left'), 'LogLite': (0, 0, -10, 'center'),
          'Denum': (0, -6, 0, 'right')}),
    ) if has(A, d)]
    if not todo:
        print('Figure 2 is skipped: no measurements of DS-1 or DS-3')
    else:
        if len(todo) < 2:
            print('Figure 2 has one panel only: %s was not measured' % ('DS-3' if todo[0][0] == 'ds1_kaggle' else 'DS-1'))
        fig, axes = plt.subplots(1, len(todo), figsize=(7.16, 3.5), squeeze=False)
        for ax, (d, title, lab), part in zip(axes[0], todo, 'ab'):
            panel(ax, A, raw, d, 'comp_s', lab, title % gb(d))
            style(ax, 'Compression time (s)' + ('\n(%s)' % part if len(todo) > 1 else ''), right=0.08)
            ax.set_ylim(bottom=0)
        axes[0][0].set_ylabel('Compression ratio')
        shown = [(t, n) for t, n in NEWER if any(k[0] in [d for d, _, _ in todo] and k[1] == t for k in raw)]
        legend(fig, 1.15 if shown else 1.10, 5 if shown else 6, shown)
        fig.tight_layout(w_pad=1.5)
        save(fig, out, 'fig2_tradeoff')

    # ---- Figure 3: ratio against restoration time, DS-1
    d = 'ds1_kaggle'
    if not any(k[0] == d and a.n and a.decomp_cpu_s for k, a in A.items()):
        print('Figure 3 is skipped: no processor times of restoration on DS-1')
    else:
        fig, ax = plt.subplots(figsize=(3.5, 3.0))
        lab = {'gzip': (0, 0, -9, 'center'), 'bzip2': (-1, 6, 0, 'left'), 'Brotli': (0, -6, -2, 'right'), 'xz': (-1, 6, 4, 'left'),
               'Zstandard': (-1, -5, 9, 'left'), 'PPMd': (-1, -7, 2, 'right'), 'CLP': (-1, 6, 0, 'left'),
               'LogReducer': (0, 7, 0, 'left'), 'HCCLog': (0, -7, 0, 'right'), 'HCCLog xz': (-1, 7, 0, 'left'),
               'zpaq': (-1, 0, 9, 'center')}
        panel(ax, A, raw, d, 'decomp_cpu_s', lab, 'DS-1 (%s)' % gb(d))
        style(ax, 'Processor time of restoration (s)', right=0.08)
        ax.set_ylim(bottom=0); ax.set_ylabel('Compression ratio')
        fig.tight_layout()
        save(fig, out, 'fig3_restore')

    # ---- Figure 4: scaling with the size of the log
    sc = []
    for p in sorted(glob.glob(os.path.join(res, 'scaling*.json'))):
        j = json.load(open(p))
        if j.get('dataset') == 'ds1_kaggle':
            sc.append(j)
    if not sc:
        print('Figure 4 is skipped: no scaling*.json of DS-1')
    else:
        fig, axes = plt.subplots(1, 2, figsize=(3.5, 2.3))
        handles = []
        for j in sorted(sc, key=lambda j: j.get('opts', '')):
            m = re.search(r'--chunk-mb (\d+)', j.get('opts', '')); n = re.search(r'--jobs (\d+)', j.get('opts', ''))
            whole = not m
            name = 'one piece' if whole else 'pieces of %s MiB, %s processes' % (m.group(1), n.group(1) if n else '1')
            look = dict(color=BLUE, linewidth=1.6, marker='o' if whole else 's', markersize=5,
                        linestyle='-' if whole else (0, (3, 1.5)), **RING)
            handles.append(Line2D([], [], label=name, **look))
            xs = [r['bytes'] / 1e9 for r in j['rows']]
            for ax, key, f in ((axes[0], 'comp_s', 1.0), (axes[1], 'comp_rss_MB', MIB / 1000)):
                ax.plot(xs, [r[key] * f for r in j['rows']], **look)
        fig.legend(handles=handles, loc='upper center', ncol=2, frameon=False, fontsize=7, labelcolor=INK2,
                   bbox_to_anchor=(0.5, 1.07), columnspacing=1.6, handlelength=2.6)
        for ax, yl, part in ((axes[0], 'Compression time (s)', 'a'), (axes[1], 'Peak memory (GB)', 'b')):
            ax.grid(True, color=GRID, linewidth=0.6); ax.set_axisbelow(True)
            for s in ('top', 'right'):
                ax.spines[s].set_visible(False)
            ax.set_xlabel('Size of the log (GB)\n(%s)' % part); ax.set_ylabel(yl); ax.set_ylim(bottom=0); ax.set_xlim(left=0)
            ax.xaxis.set_major_locator(MultipleLocator(1))
            ax.tick_params(length=2.5, width=0.6)
        fig.tight_layout(w_pad=1.0)
        save(fig, out, 'fig4_scaling')


if __name__ == '__main__':
    main()
