#!/usr/bin/env python3
"""Build a sorted, bgzipped, tabix-indexed RepeatMasker BED for T2T-CHM13 from the UCSC hub FASTA.

Author: Samuel Ahuno
Date: 2026-12-08
Purpose: the UCSC hub download (hub_*_t2tRepeatMasker.gz) is a FASTA of repeat copies whose headers carry the
    coordinates, e.g. ">hs1_t2tRepeatMasker_(ACCCTA)n#Simple_repeat range=chr1:1-2705 5'pad=0 3'pad=0 strand=+
    repeatMasking=none". This turns the headers into a BED and validates every record against the reference.

Coordinate rule: range=chrN:A-B is 1-based inclusive, so BED start = A-1 and end = B (0-based, half-open).
Validation: (1) every contig exists in the reference .fai, (2) end <= contig length, (3) the number of sequence
    bases in each record equals end - start (proves the coordinate interpretation), (4) pad == 0 and
    repeatMasking == none so the sequence is exactly the repeat.
Output columns: #chrom start end name score strand class_family. The hub carries no alignment score, so score is ".".

Usage:
    python build_t2t_rmsk.py --input hub.gz --databases_yaml databases.yaml --genome t2t_CHM13v2_plusY \
        --output out.sorted.bed.gz [--log_dir logs]
"""
import argparse
import gzip
import logging
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime

import yaml

VERSION = "0.1.0"
HEADER_RE = re.compile(
    r"^>(\S+) range=(\S+):(\d+)-(\d+) 5'pad=(\d+) 3'pad=(\d+) strand=([+-]) repeatMasking=(\S+)\s*$"
)
NAME_PREFIX = "hs1_t2tRepeatMasker_"


def setup_logging(script_name, log_dir):
    """Log to logs/{script_name}_{YYYYMMDD_HHMMSS}.log and to the console.

    Parameters: script_name (str), log_dir (str). Returns: (logging.Logger, log_path).
    Example: log, path = setup_logging("build_t2t_rmsk", "logs")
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


def read_fai(fai_path):
    """Read a samtools .fai. Returns (dict contig -> length, list of contigs in file order).

    Example: lengths, order = read_fai("genome.fa.fai")
    """
    lengths, order = {}, []
    with open(fai_path) as handle:
        for line in handle:
            fields = line.rstrip("\n").split("\t")
            lengths[fields[0]] = int(fields[1])
            order.append(fields[0])
    return lengths, order


def parse_hub(path, lengths, log):
    """Stream the hub FASTA and return validated records.

    Parameters: path (str), lengths (dict contig -> length), log (Logger).
    Returns: (records list of (chrom, start, end, name, strand, class_family), stats dict).
    Example: records, stats = parse_hub("hub.gz", {"chr1": 248387328}, log)
    """
    records, stats = [], dict(headers=0, bad_header=0, unknown_contig=0, past_end=0, len_mismatch=0,
                              nonzero_pad=0, masked=0, no_class=0)
    cur, seq_len = None, 0

    def finish():
        if cur is not None and cur[2] - cur[1] != seq_len:
            stats["len_mismatch"] += 1
            if stats["len_mismatch"] <= 5:
                log.warning("sequence length %d != end-start %d for %s:%d-%d %s",
                            seq_len, cur[2] - cur[1], cur[0], cur[1] + 1, cur[2], cur[3])

    with gzip.open(path, "rt") as handle:
        for line in handle:
            if line.startswith(">"):
                finish()
                stats["headers"] += 1
                match = HEADER_RE.match(line)
                if not match:
                    stats["bad_header"] += 1
                    cur, seq_len = None, 0
                    if stats["bad_header"] <= 5:
                        log.warning("unparsed header: %s", line.rstrip()[:150])
                    continue
                raw, chrom, start1, end1, pad5, pad3, strand, masking = match.groups()
                if chrom not in lengths:
                    stats["unknown_contig"] += 1
                if int(pad5) or int(pad3):
                    stats["nonzero_pad"] += 1
                if masking != "none":
                    stats["masked"] += 1
                start, end = int(start1) - 1, int(end1)
                if chrom in lengths and end > lengths[chrom]:
                    stats["past_end"] += 1
                label = raw[len(NAME_PREFIX):] if raw.startswith(NAME_PREFIX) else raw
                name, _, class_family = label.rpartition("#")
                if not name:
                    name, class_family = label, "."
                    stats["no_class"] += 1
                cur = (chrom, start, end, name, strand, class_family)
                records.append(cur)
                seq_len = 0
            elif cur is not None:
                seq_len += len(line.rstrip("\n"))
    finish()
    return records, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True, help="UCSC hub FASTA (.gz) of repeat copies")
    parser.add_argument("--databases_yaml", required=True, help="site databases.yaml (supplies the reference fasta)")
    parser.add_argument("--genome", required=True, help="key under reference_genomes.local, e.g. t2t_CHM13v2_plusY")
    parser.add_argument("--output", required=True, help="output .sorted.bed.gz (a .tbi is written next to it)")
    parser.add_argument("--log_dir", default="logs")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()

    started = time.time()
    log, log_path = setup_logging("build_t2t_rmsk", args.log_dir)
    log.info("=== Session ===")
    log.info("version=%s python=%s host=%s args=%s", VERSION, platform.python_version(), platform.node(), vars(args))
    log.info("log file: %s", log_path)

    if os.path.exists(args.output) or os.path.exists(args.output + ".tbi"):
        log.error("%s (or its .tbi) already exists; refusing to overwrite", args.output)
        sys.exit(1)

    log.info("=== Reference ===")
    with open(args.databases_yaml) as handle:
        fasta = yaml.safe_load(handle)["reference_genomes"]["local"][args.genome]["fasta"]
    lengths, order = read_fai(fasta + ".fai")
    log.info("reference fasta: %s ; contigs in .fai: %d", fasta, len(order))

    log.info("=== Parse hub FASTA ===")
    records, stats = parse_hub(args.input, lengths, log)
    log.info("records parsed: %d ; stats: %s", len(records), stats)
    hard_fail = stats["bad_header"] or stats["unknown_contig"] or stats["past_end"] or stats["nonzero_pad"] \
        or stats["masked"] or stats["len_mismatch"]
    if hard_fail:
        log.error("QC FAILED, not writing output: %s", stats)
        sys.exit(1)
    log.info("QC passed: every record parses, sits inside a reference contig, has pad 0, no masking, and its "
             "sequence length equals end - start")

    log.info("=== Sort (by reference contig order, then start, end, name) and write ===")
    rank = {contig: i for i, contig in enumerate(order)}
    records.sort(key=lambda r: (rank[r[0]], r[1], r[2], r[3]))
    tmp = args.output + ".partial"
    bgzip = subprocess.Popen(["bgzip", "-c"], stdin=subprocess.PIPE, stdout=open(tmp, "wb"))
    bgzip.stdin.write(b"#chrom\tstart\tend\tname\tscore\tstrand\tclass_family\n")
    for chrom, start, end, name, strand, class_family in records:
        bgzip.stdin.write(f"{chrom}\t{start}\t{end}\t{name}\t.\t{strand}\t{class_family}\n".encode())
    bgzip.stdin.close()
    if bgzip.wait() != 0:
        log.error("bgzip failed")
        sys.exit(1)
    os.replace(tmp, args.output)
    log.info("wrote %s (%d bytes)", args.output, os.path.getsize(args.output))

    log.info("=== Index ===")
    subprocess.run(["tabix", "-0", "-s", "1", "-b", "2", "-e", "3", "-c", "#", args.output], check=True)
    log.info("wrote %s.tbi (%d bytes)", args.output, os.path.getsize(args.output + ".tbi"))

    log.info("=== Verify ===")
    out_rows = sum(1 for _ in gzip.open(args.output, "rt")) - 1
    log.info("data rows out: %d (records in: %d)", out_rows, len(records))
    assert out_rows == len(records), "row count changed"
    contigs = subprocess.run(["tabix", "-l", args.output], capture_output=True, text=True, check=True).stdout.split()
    log.info("contigs in index: %d", len(contigs))
    first = order[0]
    n_tabix = len(subprocess.run(["tabix", args.output, first], capture_output=True, text=True, check=True).stdout.splitlines())
    n_mem = sum(1 for r in records if r[0] == first)
    log.info("%s rows via tabix: %d ; in memory: %d", first, n_tabix, n_mem)
    assert n_tabix == n_mem, "tabix count mismatch"
    classes = {}
    for r in records:
        top = r[5].split("/")[0]
        classes[top] = classes.get(top, 0) + 1
    log.info("records per repeat class: %s", dict(sorted(classes.items(), key=lambda kv: -kv[1])))
    digest = subprocess.run(["sha256sum", args.output], capture_output=True, text=True, check=True).stdout.split()[0]
    log.info("sha256: %s  %s", digest, args.output)
    log.info("=== Footer: runtime %.1f s ===", time.time() - started)
    log.info("=== DONE: build_t2t_rmsk.py completed successfully ===")


if __name__ == "__main__":
    main()
