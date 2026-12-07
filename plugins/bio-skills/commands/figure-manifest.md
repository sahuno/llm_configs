---
description: Record or check which script, commit and inputs produced each figure in a run. Use when the user asks which figures are final or ready to report, which script made a figure, or wants figures traced to their code before a paper, talk or revision.
argument-hint: --figure PATH --script PATH --inputs ... [--depends-on ...] | --check RUN_DIR | --atlas RUN_DIR
---

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/figure_manifest.py" $ARGUMENTS
```

Record a figure as soon as it is written — at that moment the script, inputs,
related figures, and parameters are known; a week later they are guesswork.

```bash
--figure results/<run>/figures/html/volcano.html \
--script src/04_plot_volcano.R \
--inputs results/<run>/dmr.tsv sample_sheet.tsv \
--depends-on results/<run>/figures/html/subfamily_heatmap.html \
--notes "BH q<0.05, |delta|>0.1"
```

`--check <run-dir>` lists figures on disk with no manifest row (excluding the
generated `figures/html/index.html` atlas). Run it before assembling a
manuscript: an unindexed figure cannot be traced to the code that made it.

`--atlas <run-dir>` compiles a standalone interactive **`figures/html/index.html`**
Run Figure Atlas with cross-figure search, an interactive Inputs → Scripts →
Figures → Plates dependency graph (with staleness & blast-radius highlighting),
and a Split-Screen Linked Explorer with live cross-figure brushing.

The recorded commit carries a `-dirty` suffix when the tree had uncommitted
changes — that means the commit does not fully describe the code that ran, and
saying so is the point.
