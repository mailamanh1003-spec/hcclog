#!/usr/bin/env python3
"""Figure 1 of the HCCLog paper: the compression pipeline and the round trip.

usage: make_pipeline.py <output directory>          e.g.  python3 paper/make_pipeline.py paper

Writes fig1_pipeline.png (600 dpi), .pdf and .svg. Same typeface and colours as make_figures.py:
blue = HCCLog stages, orange = the verbatim path, grey = files.
"""
import os, sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Rectangle

INK, INK2, AXIS = '#191919', '#666666', '#b5b5b5'
BLUE, ORANGE = '#257de0', '#f47230'
BLUE_FILL, ORANGE_FILL, GREY_FILL = '#eef4fc', '#fef1e9', '#f4f4f4'
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 7.5, 'text.color': INK,
                     'pdf.fonttype': 42, 'svg.fonttype': 'none'})

W, H = 7.0, 4.30
fig = plt.figure(figsize=(W, H))
ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, W); ax.set_ylim(0, H); ax.axis('off')
LINE = 0.150                                # line pitch of 7.5 pt text, inches


def box(x, y, w, h, edge, fill, lw=1.0):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0,rounding_size=0.06', linewidth=lw,
                                edgecolor=edge, facecolor=fill, zorder=2))


def text(x, y, s, size=7.5, weight='normal', color=INK, ha='left', va='top'):
    ax.text(x, y, s, fontsize=size, fontweight=weight, color=color, ha=ha, va=va, zorder=4)


def para(x, y, lines, gap=0.07, color=INK):
    """Lines of one paragraph, top-aligned at y; returns the y where the next paragraph starts."""
    for s in lines:
        text(x, y, s, color=color)
        y -= LINE
    return y - gap


def arrow(p, q, color=INK2, style='-|>', ls='-', conn=None, lw=1.0):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle=style, mutation_scale=9, linewidth=lw, color=color, linestyle=ls,
                                 connectionstyle=conn or 'arc3', shrinkA=0, shrinkB=0, zorder=3))


TOP, BOT = 4.22, 2.36                       # the row of stages
MID = (TOP + BOT) / 2
FX, FW, FH = 0.06, 0.88, 0.72               # the two file boxes

# ---- the input file
box(FX, MID - FH / 2, FW, FH, AXIS, GREY_FILL)
text(FX + FW / 2, MID + 0.05, 'Access log', weight='bold', ha='center', va='bottom')
text(FX + FW / 2, MID - 0.04, 'read as bytes', color=INK2, ha='center')

# ---- stage 1: parse
x1, w1 = 1.18, 1.70
box(x1, BOT, w1, TOP - BOT, BLUE, BLUE_FILL)
text(x1 + 0.10, TOP - 0.10, '1  Parse', size=8.5, weight='bold')
y = para(x1 + 0.10, TOP - 0.42, ['Three anchored byte', 'patterns: Combined + extra', 'field, Combined, Common', 'Log Format.'])
y = para(x1 + 0.10, y, ['Line ending recorded.'])
para(x1 + 0.10, y, ['Timestamp converted to UTC', 'seconds; it must render', 'back to the same bytes.'])

# ---- stage 2: encode
x2, w2 = 3.08, 2.78
box(x2, BOT, w2, TOP - BOT, BLUE, BLUE_FILL)
text(x2 + 0.10, TOP - 0.10, '2  Encode, one column per field', size=8.5, weight='bold')
rows = [('client host', 'rank among recent hosts'),
        ('timestamp', 'one-byte differences'),
        ('URL or request', 'dictionary of repeated values'),
        ('status', 'one byte'),
        ('response size', 'predicted from request, status'),
        ('referrer', 'predicted from client host'),
        ('user agent', 'predicted from client host'),
        ('other fields', 'dictionary')]
y = TOP - 0.42
for a, b in rows:
    text(x2 + 0.10, y, a, color=INK2)
    text(x2 + 1.00, y, b)
    y -= 0.172

# ---- stage 3: pack
x3, w3 = 6.08, 0.88
box(x3, BOT, w3, TOP - BOT, BLUE, BLUE_FILL)
text(x3 + 0.09, TOP - 0.10, '3  Pack', size=8.5, weight='bold')
y = para(x3 + 0.09, TOP - 0.42, ['Documented', 'binary layout.'])
y = para(x3 + 0.09, y, ['Zstandard', 'or xz.'])
para(x3 + 0.09, y, ['Length and', 'CRC-32 of', 'the text.'])

arrow((FX + FW, MID), (x1, MID))
arrow((x1 + w1, MID), (x2, MID))
arrow((x2 + w2, MID), (x3, MID))

# ---- the verbatim path
xv, wv, yv, hv = 1.46, 2.82, 1.44, 0.62
box(xv, yv, wv, hv, ORANGE, ORANGE_FILL)
text(xv + 0.10, yv + hv - 0.09, 'Verbatim lines', size=8.5, weight='bold')
para(xv + 0.10, yv + hv - 0.31, ['no pattern matched, or the timestamp differs:', 'stored unchanged, with their positions in the log'])
arrow((x1 + 0.70, BOT), (x1 + 0.70, yv + hv), color=ORANGE)
arrow((xv + wv, yv + hv / 2), (x3 + 0.26, BOT), color=ORANGE, conn='angle,angleA=0,angleB=90,rad=0')

# ---- the archive
ya, ha_ = 0.50, 0.40
xa, xe = x2, x3 + w3
wm = 1.02
x = xa
for i in range(3):
    ax.add_patch(Rectangle((x, ya), wm, ha_, linewidth=1.0, edgecolor=BLUE, facecolor='white', zorder=2))
    text(x + wm / 2, ya + ha_ / 2, 'member %d' % (i + 1), ha='center', va='center')
    x += wm
ax.add_patch(Rectangle((x, ya), xe - x, ha_, linewidth=1.0, edgecolor=BLUE, facecolor='white', zorder=2,
                       linestyle=(0, (3, 2))))
text((x + xe) / 2, ya + ha_ / 2, '. . .', ha='center', va='center')
text(xa, ya + ha_ + 0.07, 'Archive', size=8.5, weight='bold', va='bottom')
text(xa + 0.58, ya + ha_ + 0.075, 'one member per piece of the log', color=INK2, va='bottom')
para(xa, ya - 0.07, ['member = "HCCv3", length, compressed columns and verbatim lines',
                     '--chunk-mb cuts the log into pieces; --jobs compresses them in parallel'], color=INK2)
arrow((x3 + 0.62, BOT), (x3 + 0.62, ya + ha_))

# ---- the restored file and the round trip
yc = ya + ha_ / 2
box(FX, yc - FH / 2, FW, FH, AXIS, GREY_FILL)
text(FX + FW / 2, yc + 0.05, 'Restored log', weight='bold', ha='center', va='bottom')
text(FX + FW / 2, yc - 0.04, 'file or stdout', color=INK2, ha='center')
arrow((xa, yc), (FX + FW, yc))
xm = (xa + FX + FW) / 2
text(xm, yc + 0.06, 'decompress: rebuild every line,', color=INK2, ha='center', va='bottom')
text(xm, yc - 0.07, 'check length and CRC-32', color=INK2, ha='center', va='top')
y0, y1 = MID - FH / 2, yc + FH / 2
arrow((FX + FW / 2, y0), (FX + FW / 2, y1), color=AXIS, style='<|-|>', ls=(0, (3, 2)))
text(FX + FW / 2 + 0.07, (y0 + y1) / 2 + 0.02, 'identical,', color=INK2, va='bottom')
text(FX + FW / 2 + 0.07, (y0 + y1) / 2 - 0.02, 'byte for byte', color=INK2, va='top')

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
for ext in ('png', 'pdf', 'svg'):
    fig.savefig(os.path.join(out, 'fig1_pipeline.' + ext), dpi=600, facecolor='white')
