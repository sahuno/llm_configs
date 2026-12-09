#!/usr/bin/env python3
"""Compare the repeatmasker.org and UCSC RepeatMasker files registered for one genome build.

Author: Samuel Ahuno
Date: 2026-12-08
Purpose: both sources are registered in databases.yaml for hg38 and mm10. Report where they disagree: row counts,
    contigs, exact records, scores, repeat names, class names and what the files say about the library version.

Inputs (paths come from databases.yaml, none hard-coded):
    repeatmasker.org: repMaskerBed (10-column BED built from the .out), repMaskerOut (.out.gz), and the sibling
        rmsk_L1_<genome>.bed.gz in the same folder.
    UCSC: repMaskerUCSC (6 columns: chrom start end name score strand, no header, no class) and repMaskerUCSC_L1.
Record key = chrom, start, end, strand, name (both sources are 0-based half-open BED).
Class names exist only in the repeatmasker.org file; UCSC repeat names are mapped to a class through it.

Usage:
    python compare_repeat_sources.py --databases_yaml databases.yaml --genome hg38 --out_dir results/<run> [--log_dir logs]
"""
import argparse
import gzip
import logging
import os
import platform
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime

import yaml

VERSION = "0.1.0"


def setup_logging(script_name, log_dir):
    """Log to logs/{script_name}_{YYYYMMDD_HHMMSS}.log and the console. Returns (Logger, path).

    Example: log, path = setup_logging("compare_repeat_sources", "logs")
    """
    os.makedirs(log_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = os.path.join(log_dir, f"{script_name}_{stamp}.log")
    logger = logging.getLogger(script_name)
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%F %T")
    for handler in (logging.FileHandler(log_path), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    return logger, log_path


def open_text(path):
    """Open a plain or .gz text file for reading. Example: open_text('a.bed.gz')."""
    return gzip.open(path, "rt") if path.endswith(".gz") else open(path)


def read_bed(path, log, label):
    """Read a BED-like file (skipping '#' lines) into a list of field lists.

    Parameters: path (str), log (Logger), label (str). Returns list of lists of str.
    Example: rows = read_bed('x.bed', log, 'x')
    """
    rows = []
    with open_text(path) as handle:
        for line in handle:
            if line.startswith("#") or not line.strip():
                continue
            rows.append(line.rstrip("\n").split("\t"))
    log.info("%s: %d data rows, %d columns in the first row (%s)", label, len(rows), len(rows[0]), path)
    return rows


def key_of(row):
    """Record key chrom|start|end|strand|name from a BED row (strand is column 6, name column 4)."""
    return f"{row[0]}|{row[1]}|{row[2]}|{row[5]}|{row[3]}"


def top(counter, n=15):
    """Return the n most common items of a Counter as 'item=count' strings."""
    return [f"{k}={v}" for k, v in counter.most_common(n)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--databases_yaml", required=True)
    parser.add_argument("--genome", required=True, help="hg38 or mm10")
    parser.add_argument("--out_dir", required=True)
    parser.add_argument("--log_dir", default="logs")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()

    started = time.time()
    log, log_path = setup_logging(f"compare_repeat_sources_{args.genome}", args.log_dir)
    log.info("=== Session ===")
    log.info("version=%s python=%s host=%s args=%s", VERSION, platform.python_version(), platform.node(), vars(args))
    os.makedirs(args.out_dir, exist_ok=True)

    with open(args.databases_yaml) as handle:
        entry = yaml.safe_load(handle)["reference_genomes"]["local"][args.genome]
    rm_bed, rm_out = entry["repMaskerBed"], entry["repMaskerOut"]
    rm_l1 = os.path.join(os.path.dirname(rm_bed), f"rmsk_L1_{args.genome}.bed.gz")
    uc_bed, uc_l1 = entry["repMaskerUCSC"], entry["repMaskerUCSC_L1"]
    log.info("repeatmasker.org version string in registry: %s", entry.get("version"))
    for label, path in (("rm.org bed", rm_bed), ("rm.org .out", rm_out), ("rm.org L1", rm_l1),
                        ("UCSC bed", uc_bed), ("UCSC L1", uc_l1)):
        log.info("input %-11s %s (exists=%s)", label, path, os.path.exists(path))
        if not os.path.exists(path):
            log.error("missing input")
            sys.exit(1)

    report = {}

    log.info("=== Row counts ===")
    rm = read_bed(rm_bed, log, "rm.org all-repeats")
    uc = read_bed(uc_bed, log, "UCSC rmsk")
    rml1 = read_bed(rm_l1, log, "rm.org L1")
    ucl1 = read_bed(uc_l1, log, "UCSC L1")
    with open_text(rm_out) as handle:
        out_lines = [ln for ln in handle]
    out_data = sum(1 for ln in out_lines[3:] if len(ln.split()) >= 11)
    log.info("rm.org .out: %d lines, %d data records (lines after the 3 header lines with >= 11 fields)",
             len(out_lines), out_data)
    log.info(".out header lines: %r | %r", out_lines[0].strip()[:90], out_lines[1].strip()[:90])
    del out_lines
    report.update(rows_rm_all=len(rm), rows_ucsc=len(uc), rows_rm_L1=len(rml1), rows_ucsc_L1=len(ucl1),
                  rows_rm_out=out_data)

    log.info("=== Contigs ===")
    rm_chr, uc_chr = Counter(r[0] for r in rm), Counter(r[0] for r in uc)
    only_rm_chr, only_uc_chr = sorted(set(rm_chr) - set(uc_chr)), sorted(set(uc_chr) - set(rm_chr))
    log.info("contigs: rm.org %d, UCSC %d, shared %d", len(rm_chr), len(uc_chr), len(set(rm_chr) & set(uc_chr)))
    log.info("contigs only in rm.org: %d (%s rows) e.g. %s", len(only_rm_chr), sum(rm_chr[c] for c in only_rm_chr), only_rm_chr[:8])
    log.info("contigs only in UCSC: %d (%s rows) e.g. %s", len(only_uc_chr), sum(uc_chr[c] for c in only_uc_chr), only_uc_chr[:8])
    diffs = sorted(((uc_chr.get(c, 0) - rm_chr.get(c, 0), c) for c in set(rm_chr) | set(uc_chr)), key=lambda t: -abs(t[0]))
    log.info("largest per-contig row differences (UCSC minus rm.org): %s", [f"{c}:{d:+d}" for d, c in diffs[:10]])
    report.update(contigs_rm=len(rm_chr), contigs_ucsc=len(uc_chr), contigs_only_rm=len(only_rm_chr),
                  contigs_only_ucsc=len(only_uc_chr))

    log.info("=== Exact records (chrom, start, end, strand, name) ===")
    rm_keys = Counter(key_of(r) for r in rm)
    uc_keys = Counter(key_of(r) for r in uc)
    shared = rm_keys & uc_keys
    n_shared = sum(shared.values())
    only_rm = rm_keys - uc_keys
    only_uc = uc_keys - rm_keys
    log.info("records: rm.org %d, UCSC %d, identical in both %d (%.2f%% of rm.org, %.2f%% of UCSC)",
             len(rm), len(uc), n_shared, 100 * n_shared / len(rm), 100 * n_shared / len(uc))
    log.info("only in rm.org: %d ; only in UCSC: %d", sum(only_rm.values()), sum(only_uc.values()))
    dup_rm, dup_uc = sum(v - 1 for v in rm_keys.values()), sum(v - 1 for v in uc_keys.values())
    log.info("duplicate identical records within a file: rm.org %d, UCSC %d", dup_rm, dup_uc)
    report.update(records_identical=n_shared, records_only_rm=sum(only_rm.values()), records_only_ucsc=sum(only_uc.values()))

    log.info("=== Same locus, different name or strand (coordinates only) ===")
    rm_loc = Counter((r[0], r[1], r[2]) for r in rm)
    uc_loc = Counter((r[0], r[1], r[2]) for r in uc)
    loc_shared = sum((rm_loc & uc_loc).values())
    log.info("records sharing chrom+start+end: %d (vs %d identical records)", loc_shared, n_shared)
    ex_rm = [k for k in only_rm][:200000]
    same_loc_diff = 0
    examples = []
    uc_by_loc = defaultdict(list)
    for r in uc:
        if key_of(r) in only_uc:
            uc_by_loc[(r[0], r[1], r[2])].append((r[3], r[5], r[4]))
    for k in ex_rm:
        chrom, start, end, strand, name = k.split("|")
        hit = uc_by_loc.get((chrom, start, end))
        if hit:
            same_loc_diff += 1
            if len(examples) < 10:
                examples.append((k, hit))
    log.info("of the first %d rm.org-only records, %d share a locus with a UCSC-only record; examples (rm.org key | UCSC name,strand,score): %s",
             len(ex_rm), same_loc_diff, examples)
    off_by_one = 0
    uc_starts = set((r[0], int(r[1]), int(r[2]), r[3]) for r in uc)
    for k in ex_rm[:20000]:
        chrom, start, end, strand, name = k.split("|")
        if (chrom, int(start) - 1, int(end), name) in uc_starts or (chrom, int(start) + 1, int(end), name) in uc_starts:
            off_by_one += 1
    log.info("of the first 20000 rm.org-only records, %d have a UCSC record with start +-1 and the same name (off-by-one test)", off_by_one)
    del uc_starts, uc_by_loc, ex_rm

    log.info("=== Scores on identical records ===")
    rm_score = {}
    for r in rm:
        rm_score.setdefault(key_of(r), r[4])
    n_same = n_diff = 0
    score_examples = []
    for r in uc:
        k = key_of(r)
        if k in shared and k in rm_score:
            if rm_score[k] == r[4]:
                n_same += 1
            else:
                n_diff += 1
                if len(score_examples) < 5:
                    score_examples.append((k, rm_score[k], r[4]))
    log.info("identical records with the same score: %d ; different score: %d ; examples %s", n_same, n_diff, score_examples)
    report.update(score_same=n_same, score_diff=n_diff)
    del rm_score

    log.info("=== Repeat names ===")
    rm_names, uc_names = Counter(r[3] for r in rm), Counter(r[3] for r in uc)
    only_rm_names, only_uc_names = set(rm_names) - set(uc_names), set(uc_names) - set(rm_names)
    log.info("distinct names: rm.org %d, UCSC %d, shared %d", len(rm_names), len(uc_names), len(set(rm_names) & set(uc_names)))
    log.info("names only in rm.org: %d (%d rows) top: %s", len(only_rm_names), sum(rm_names[n] for n in only_rm_names),
             top(Counter({n: rm_names[n] for n in only_rm_names})))
    log.info("names only in UCSC: %d (%d rows) top: %s", len(only_uc_names), sum(uc_names[n] for n in only_uc_names),
             top(Counter({n: uc_names[n] for n in only_uc_names})))
    count_diff = Counter({n: uc_names.get(n, 0) - rm_names.get(n, 0) for n in set(rm_names) | set(uc_names)})
    gain = [(n, d) for n, d in count_diff.most_common(15)]
    loss = [(n, d) for n, d in sorted(count_diff.items(), key=lambda t: t[1])[:15]]
    log.info("names with more rows in UCSC (UCSC minus rm.org): %s", gain)
    log.info("names with more rows in rm.org: %s", loss)
    with open(os.path.join(args.out_dir, f"{args.genome}_name_count_differences.tsv"), "w") as handle:
        handle.write("#name\trm_org_rows\tucsc_rows\tucsc_minus_rm_org\n")
        for n, d in sorted(count_diff.items(), key=lambda t: -abs(t[1])):
            if d:
                handle.write(f"{n}\t{rm_names.get(n, 0)}\t{uc_names.get(n, 0)}\t{d}\n")
    report.update(names_rm=len(rm_names), names_ucsc=len(uc_names), names_only_rm=len(only_rm_names), names_only_ucsc=len(only_uc_names))

    log.info("=== Class names (class exists only in the rm.org file) ===")
    name_class = defaultdict(set)
    for r in rm:
        name_class[r[3]].add(r[9])
    ambiguous = {n: c for n, c in name_class.items() if len(c) > 1}
    log.info("rm.org distinct class/family: %d ; names mapping to more than one class/family: %d e.g. %s",
             len({r[9] for r in rm}), len(ambiguous), list(ambiguous.items())[:5])
    rm_cls = Counter(r[9].split("/")[0] for r in rm)
    uc_cls = Counter()
    unmapped = Counter()
    for r in uc:
        classes = name_class.get(r[3])
        if not classes:
            uc_cls["UNMAPPED"] += 1
            unmapped[r[3]] += 1
        else:
            uc_cls[sorted(classes)[0].split("/")[0]] += 1
    log.info("rm.org rows per class: %s", top(rm_cls, 20))
    log.info("UCSC rows per class (class looked up by repeat name in rm.org; first class if ambiguous): %s", top(uc_cls, 20))
    log.info("UCSC rows whose name has no class in rm.org: %d across %d names, top: %s",
             uc_cls["UNMAPPED"], len(unmapped), top(unmapped, 15))
    per_class = {c: (rm_cls.get(c, 0), uc_cls.get(c, 0)) for c in set(rm_cls) | set(uc_cls)}
    with open(os.path.join(args.out_dir, f"{args.genome}_class_counts.tsv"), "w") as handle:
        handle.write("#class\trm_org_rows\tucsc_rows_via_name_lookup\tdifference\n")
        for c, (a, b) in sorted(per_class.items(), key=lambda t: -abs(t[1][1] - t[1][0])):
            handle.write(f"{c}\t{a}\t{b}\t{b - a}\n")

    log.info("=== L1 subsets ===")
    rl1_keys, ul1_keys = Counter(key_of(r) for r in rml1), Counter(key_of(r) for r in ucl1)
    sh = sum((rl1_keys & ul1_keys).values())
    log.info("L1 rows: rm.org %d, UCSC %d, identical %d, only rm.org %d, only UCSC %d",
             len(rml1), len(ucl1), sh, sum((rl1_keys - ul1_keys).values()), sum((ul1_keys - rl1_keys).values()))
    l1_from_all = sum(1 for r in rm if r[9].startswith("LINE/L1"))
    log.info("rm.org all-repeats rows with class LINE/L1*: %d (vs rm.org L1 bed %d)", l1_from_all, len(rml1))
    log.info("L1 names only in UCSC L1 file: %s ; only in rm.org L1 file: %s",
             top(Counter({n: c for n, c in Counter(r[3] for r in ucl1).items() if n not in {r[3] for r in rml1}}), 10),
             top(Counter({n: c for n, c in Counter(r[3] for r in rml1).items() if n not in {r[3] for r in ucl1}}), 10))

    log.info("=== Library version: what the files themselves say ===")
    log.info("rm.org: version string in registry/path = %s ; the .out header has no version line (see header lines above)", entry.get("version"))
    log.info("UCSC: the BED files carry no version, date or program line; version is NOT recoverable from them")

    log.info("=== Summary %s ===", args.genome)
    for k, v in report.items():
        log.info("  %s = %s", k, v)
    log.info("=== Footer: runtime %.1f s ===", time.time() - started)
    log.info("=== DONE: compare_repeat_sources.py %s completed successfully ===", args.genome)


if __name__ == "__main__":
    main()
