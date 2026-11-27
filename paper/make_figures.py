#!/usr/bin/env python3
"""Figures 2 and 3 of the HCCLog paper, drawn from the benchmark results.

usage: make_figures.py <results directory with sweep_all.csv> <output directory>
       e.g.  python3 paper/make_figures.py benchmarks/results/paper-2026-11 paper

fig2_tradeoff_ds1   compression ratio against compression speed on the 3.5 GB log, every codec at every level
fig3_tradeoff_small the same for the three smaller public logs
Each figure is written as .png (600 dpi), .pdf and .svg.

Reading the figures: one hue per tool that is the subject (HCCLog 3.0 blue, HCCLog 2.0.1 orange); the
general-purpose compressors are context, drawn in grey and told apart by marker shape and a label on the curve.
Filled markers = one process / one thread. Hollow markers = several processes or threads.
"""
import csv, os, sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

INK, INK2, GRID, AXIS = '#191919', '#666666', '#e7e7e7', '#c2c2c2'
BLUE, ORANGE, GREY = '#257de0', '#f47230', '#8c8c8c'       # HCCLog 3.0, HCCLog 2.0.1, general-purpose compressors
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 8, 'axes.edgecolor': AXIS, 'axes.linewidth': 0.6,
                     'xtick.color': INK2, 'ytick.color': INK2, 'axes.labelcolor': INK2, 'text.color': INK,
                     'pdf.fonttype': 42, 'svg.fonttype': 'none'})

BASELINES = [   # codec, label, marker, levels in drawing order
    ('gzip', 'gzip', 'v', ['1', '6', '9']),
    ('bzip2', 'bzip2', 'D', ['9']),
    ('brotli', 'brotli', 'P', ['5', '9', '11']),
    ('xz', 'xz', 's', ['0', '3', '6', '9', '9e']),
    ('zstd', 'zstd', '^', ['1', '3', '10', '15', '19', '22']),
    ('ppmd', 'PPMd', 'o', ['H:6:16', 'H:8:256', 'H:16:1024', 'H:32:1024']),
]


def load(path):
    data = {}
    with open(path, newline='') as f:
        for r in csv.DictReader(f):
            if r['ok'] != 'True':
                raise SystemExit('a row did not restore exactly: %r' % r)
            data[(r['dataset'], r['codec'], r['param'])] = (float(r['comp_MBps']), float(r['ratio']))
    return data


def pts(data, ds, codec, params):
    return [data[(ds, codec, p)] for p in params if (ds, codec, p) in data]


def label(ax, xy, text, dx, dy, ha='left', va='center', color=INK2, weight='normal'):
    ax.annotate(text, xy, xytext=(dx, dy), textcoords='offset points', ha=ha, va=va, color=color, fontsize=7.5,
                fontweight=weight)


def legend_handles(hollow):
    h = [Line2D([], [], color=BLUE, marker='o', linewidth=1.8, markersize=6, label='HCCLog 3.0 (this work)'),
         Line2D([], [], color=ORANGE, marker='o', linewidth=1.6, markersize=6, label='HCCLog 2.0.1')]
    for _, name, marker, _ in BASELINES:
        h.append(Line2D([], [], color=GREY, marker=marker, linewidth=1.2, markersize=5.5, label=name))
    h.append(Line2D([], [], color=GREY, marker='X', linestyle='none', markersize=6.5, label='7-Zip program'))
    if hollow:
        h.append(Line2D([], [], color=INK2, marker='o', linestyle='none', markersize=6, markerfacecolor='white',
                        label='hollow: several processes or threads'))
    return h


def panel(ax, data, ds, lab, title, legend=True, xlim=None, ylim=None):
    ax.set_xscale('log')
    ax.grid(True, which='major', color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    ring = dict(markeredgecolor='white', markeredgewidth=1.0)
    for codec, name, marker, params in BASELINES:
        p = pts(data, ds, codec, params)
        if not p:
            continue
        ax.plot(*zip(*p), color=GREY, linewidth=1.2, marker=marker, markersize=5.5, zorder=2, **ring)
        if codec in lab:
            i, dx, dy, ha = lab[codec]
            label(ax, p[i], name, dx, dy, ha)
    for param, name in (('ppmd:32:1024', '7-Zip PPMd'), ('lzma2:9', '7-Zip Ultra'), ('lzma2:9:mt', '7-Zip Ultra,\n12 threads')):
        p = pts(data, ds, '7z', [param])
        if p:
            hollow = param.endswith(':mt')
            ax.plot(*p[0], color=GREY, marker='X', markersize=6.5, linestyle='none', zorder=2,
                    markerfacecolor='white' if hollow else GREY, markeredgecolor=GREY if hollow else 'white',
                    markeredgewidth=1.0)
            if param in lab:
                i, dx, dy, ha = lab[param]
                label(ax, p[0], lab.get(param + '_text', name), dx, dy, ha)
    p = pts(data, ds, 'hcclog', ['3', 'cli', '19'])
    ax.plot(*zip(*p), color=ORANGE, linewidth=1.6, marker='o', markersize=6, zorder=3, **ring)
    if 'hcclog' in lab:
        i, dx, dy, ha = lab['hcclog']
        label(ax, p[i], 'HCCLog 2.0.1', dx, dy, ha, color=INK)
    p = pts(data, ds, 'hcclog3', ['zstd:3', 'cli', 'zstd:19'])
    ax.plot(*zip(*p), color=BLUE, linewidth=1.8, marker='o', markersize=6.5, zorder=4, **ring)
    i, dx, dy, ha = lab['hcclog3']
    label(ax, p[1], lab.get('hcclog3_text', 'HCCLog 3.0\n(default)'), dx, dy, ha, color=INK, weight='bold')
    q = pts(data, ds, 'hcclog3', ['xz:6', 'xz:9'])
    ax.plot(*zip(*q), color=BLUE, linewidth=1.8, marker='s', markersize=6, zorder=4, **ring)
    i, dx, dy, ha = lab['hcclog3xz']
    label(ax, q[-1], lab.get('hcclog3xz_text', 'HCCLog 3.0,\nxz back-end'), dx, dy, ha, color=INK)
    multi = [(k[2], v) for k, v in data.items() if k[0] == ds and k[1] == 'hcclog3' and '/j' in k[2] and not k[2].endswith('/j1')]
    if multi and 'multi' in lab:
        best = {}
        for param, v in multi:                       # per piece size: the run with the most processes, up to 8
            c, j = param.split('/')[1], int(param.split('/j')[1])
            if j <= 8 and (c not in best or j > best[c][0]):
                best[c] = (j, v)
        m = sorted(v for _, v in best.values())
        ax.plot(*zip(*m), color=BLUE, linewidth=1.2, marker='o', markersize=6.5, zorder=4, markerfacecolor='white',
                markeredgecolor=BLUE, markeredgewidth=1.4)
        i, dx, dy, ha = lab['multi']
        label(ax, m[i], lab.get('multi_text', 'HCCLog 3.0, in pieces,\n4-8 processes'), dx, dy, ha, color=INK)
    ax.set_title(title, loc='left', fontsize=8.5, color=INK, pad=6)
    ax.set_xlabel('Compression speed, MB/s (log scale)')
    if xlim:
        ax.set_xlim(*xlim)
    if ylim:
        ax.set_ylim(*ylim)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: '%g' % v))
    if legend:
        ax.set_xticks([2, 5, 10, 20, 50, 100, 200, 500, 1000])
        ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.tick_params(length=2.5, width=0.6)
    if legend:
        ax.legend(handles=legend_handles(True), loc='upper center', bbox_to_anchor=(0.5, -0.14), ncol=5, frameon=False,
                  fontsize=7.5, labelcolor=INK2, handlelength=2.2, columnspacing=1.6)


def save(fig, out, name):
    for ext in ('png', 'pdf', 'svg'):
        fig.savefig(os.path.join(out, name + '.' + ext), dpi=600, bbox_inches='tight', facecolor='white')
    plt.close(fig)


def main():
    res, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    data = load(os.path.join(res, 'sweep_all.csv'))

    fig, ax = plt.subplots(figsize=(7.0, 4.6))
    lab = {'gzip': (0, 7, 0, 'left'), 'brotli': (0, 0, -10, 'center'), 'xz': (0, 7, -3, 'left'),
           'zstd': (0, 0, 8, 'center'), 'ppmd': (-1, 0, 8, 'center'), 'ppmd:32:1024': (0, 8, 0, 'left'),
           'ppmd:32:1024_text': '7-Zip PPMd: 46.9', 'lzma2:9:mt': (0, 8, 8, 'left'),
           'hcclog': (2, -8, 2, 'right'), 'hcclog3': (1, 9, 3, 'left'), 'hcclog3_text': 'HCCLog 3.0\n(default): 67.0',
           'hcclog3xz': (0, 9, 1, 'left'), 'hcclog3xz_text': 'HCCLog 3.0,\nxz back-end: 81.7', 'multi': (-1, 9, 0, 'left')}
    panel(ax, data, 'ds1_kaggle', lab, 'DS-1: access log of an online shop, 3.5 GB', xlim=(1.2, 1500), ylim=(0, 90))
    ax.set_ylabel('Compression ratio (original size / archive size)')
    save(fig, out, 'fig2_tradeoff_ds1')

    fig, axes = plt.subplots(1, 3, figsize=(7.2, 3.3), sharey=False)
    short = {'hcclog3_text': 'default', 'hcclog3xz_text': 'xz back-end'}
    cfg = [
        ('ds2_apache', 'DS-2: Apache sample log, 2.4 MB', (0.5, 1500), (0, 36),
         dict(short, ppmd=(-1, 20, 0, 'left'), zstd=(0, 0, 8, 'center'), xz=(-1, -3, 8, 'right'),
              hcclog3=(1, 24, -6, 'left'), hcclog3xz=(0, 8, 9, 'left'))),
        ('ds3_nasa_aug95', 'DS-3: NASA, August 1995, 168 MB', (0.3, 1500), (0, 48),
         dict(short, ppmd=(-1, 0, 9, 'center'), zstd=(0, 0, 8, 'center'), xz=(-1, 0, -10, 'center'),
              hcclog3=(1, 8, 1, 'left'), hcclog3xz=(0, 8, 1, 'left'))),
        ('ds4_nasa_jul95', 'DS-4: NASA, July 1995, 205 MB', (0.3, 1500), (0, 48),
         dict(short, ppmd=(-1, 0, 9, 'center'), zstd=(0, 0, 8, 'center'), xz=(-1, 0, -10, 'center'),
              hcclog3=(1, 8, 8, 'left'), hcclog3xz=(0, 8, 1, 'left'),
              multi=(-1, 8, -3, 'left'), multi_text='in pieces,\n4 processes')),
    ]
    for ax, (ds, title, xlim, ylim, lab) in zip(axes, cfg):
        panel(ax, data, ds, lab, title, legend=False, xlim=xlim, ylim=ylim)
    axes[0].set_ylabel('Compression ratio (original size / archive size)')
    fig.legend(handles=legend_handles(True), loc='upper center', ncol=5, frameon=False, fontsize=7.5, labelcolor=INK2,
               bbox_to_anchor=(0.5, 1.12), columnspacing=1.6, handlelength=2.2)
    fig.tight_layout(w_pad=1.2)
    save(fig, out, 'fig3_tradeoff_small')


if __name__ == '__main__':
    main()
