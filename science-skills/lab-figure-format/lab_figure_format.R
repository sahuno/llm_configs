# ---------------------------------------------------------------------------
# lab_figure_format.R
# Author : Samuel Ahuno
# Purpose: 4-format (PNG, PDF, SVG, interactive HTML) export helper for R /
#          ggplot2 figures using the shared lab-figure-format HTML5 Canvas
#          engine (zero-CDN, memory-safe TypedArray packing, O(1) dot clicks).
#
# Usage:
#   source("<path-to>/science-skills/lab-figure-format/lab_figure_format.R")
#   save_figure_4fmt(p, "volcano_all_contrasts", outdir = "results/run/figures",
#                    width = 7.2, height = 5.0, data = df)
# ---------------------------------------------------------------------------

.lab_fig_script_dir <- function() {
  # Resolve directory of this sourced file so sibling interactive_html.py is found
  frames <- sys.frames()
  for (i in rev(seq_along(frames))) {
    of <- frames[[i]]$ofile
    if (!is.null(of) && file.exists(of)) {
      return(dirname(normalizePath(of, mustWork = TRUE)))
    }
  }
  getwd()
}

.LAB_FIG_DIR <- .lab_fig_script_dir()

.to_hex_safe <- function(col, fallback = "#0072b2") {
  if (is.null(col) || length(col) == 0 || is.na(col) || !nzchar(col)) return(fallback)
  tryCatch({
    rgb_m <- grDevices::col2rgb(col)
    sprintf("#%02x%02x%02x", rgb_m[1, 1], rgb_m[2, 1], rgb_m[3, 1])
  }, error = function(e) fallback)
}

.pack_f32_b64 <- function(vec) {
  con <- rawConnection(raw(0), "wb")
  on.exit(close(con), add = TRUE)
  writeBin(as.numeric(vec), con, size = 4, endian = "little")
  raw_bytes <- rawConnectionValue(con)
  list(
    b64 = jsonlite::base64_enc(raw_bytes),
    enc = "raw",
    dtype = "f32",
    n = length(vec)
  )
}

.pack_u16_b64 <- function(vec) {
  con <- rawConnection(raw(0), "wb")
  on.exit(close(con), add = TRUE)
  writeBin(as.integer(vec), con, size = 2, endian = "little")
  raw_bytes <- rawConnectionValue(con)
  list(
    b64 = jsonlite::base64_enc(raw_bytes),
    enc = "raw",
    dtype = "u16",
    n = length(vec)
  )
}

.extract_ggplot_scene <- function(plot, stem, width, height, data = NULL,
                                  title = NULL, notes = NULL) {
  b <- ggplot2::ggplot_build(plot)
  layout_df <- b$layout$layout
  n_panels <- nrow(layout_df)
  panel_letters <- LETTERS

  # Grid geometry for facets
  max_row <- max(layout_df$ROW)
  max_col <- max(layout_df$COL)
  gap_x <- if (max_col > 1) 0.06 else 0.0
  gap_y <- if (max_row > 1) 0.08 else 0.0
  cell_w <- (0.88 - gap_x * (max_col - 1)) / max_col
  cell_h <- (0.82 - gap_y * (max_row - 1)) / max_row

  xlab <- plot$labels$x %||% ""
  ylab <- plot$labels$y %||% ""
  main_title <- title %||% plot$labels$title %||% gsub("_", " ", stem)

  panels <- vector("list", n_panels)
  total_points <- 0L

  # Optional full data frame for metadata lookup
  meta_df <- if (!is.null(data)) as.data.frame(data) else if (is.data.frame(plot$data)) as.data.frame(plot$data) else NULL

  for (pi in seq_len(n_panels)) {
    p_id <- layout_df$PANEL[pi]
    r_idx <- layout_df$ROW[pi]
    c_idx <- layout_df$COL[pi]
    pp <- b$layout$panel_params[[pi]]
    xlim <- pp$x.range %||% c(0, 1)
    ylim <- pp$y.range %||% c(0, 1)

    # Facet strip title if present
    facet_cols <- setdiff(colnames(layout_df), c("PANEL", "ROW", "COL", "SCALE_X", "SCALE_Y"))
    p_title <- if (length(facet_cols) > 0) {
      paste(vapply(facet_cols, function(fc) as.character(layout_df[[fc]][pi]), character(1)), collapse = " | ")
    } else if (n_panels == 1) {
      plot$labels$title %||% ""
    } else {
      paste("Panel", pi)
    }

    # Categorical ticks if discrete scale
    xticks <- NULL
    if (!is.null(pp$x) && inherits(pp$x$scale, "ScaleDiscrete")) {
      br <- pp$x$get_breaks()
      lb <- pp$x$get_labels()
      if (length(br) > 0 && length(br) == length(lb)) {
        xticks <- list(pos = I(as.numeric(seq_along(br))), labels = I(as.character(lb)))
      }
    }
    yticks <- NULL
    if (!is.null(pp$y) && inherits(pp$y$scale, "ScaleDiscrete")) {
      br <- pp$y$get_breaks()
      lb <- pp$y$get_labels()
      if (length(br) > 0 && length(br) == length(lb)) {
        yticks <- list(pos = I(as.numeric(seq_along(br))), labels = I(as.character(lb)))
      }
    }

    layers <- list()
    reflines <- list()
    s_idx <- 0L

    for (li in seq_along(b$data)) {
      ld <- b$data[[li]]
      if (is.null(ld) || nrow(ld) == 0) next
      if ("PANEL" %in% colnames(ld)) {
        ld <- ld[as.character(ld$PANEL) == as.character(p_id), , drop = FALSE]
      }
      if (nrow(ld) == 0) next
      geom_cls <- class(plot$layers[[li]]$geom)[1]

      if (geom_cls == "GeomHline" && "yintercept" %in% colnames(ld)) {
        for (k in seq_len(nrow(ld))) {
          reflines[[length(reflines) + 1L]] <- list(
            orient = "h", value = as.numeric(ld$yintercept[k]),
            color = .to_hex_safe(ld$colour[k], "#64748b"),
            alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.8,
            ls = if ("linetype" %in% colnames(ld) && ld$linetype[k] %in% c("dashed", "2")) "dashed" else "solid",
            lw = 1.0, label = ""
          )
        }
        next
      }
      if (geom_cls == "GeomVline" && "xintercept" %in% colnames(ld)) {
        for (k in seq_len(nrow(ld))) {
          reflines[[length(reflines) + 1L]] <- list(
            orient = "v", value = as.numeric(ld$xintercept[k]),
            color = .to_hex_safe(ld$colour[k], "#64748b"),
            alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.8,
            ls = if ("linetype" %in% colnames(ld) && ld$linetype[k] %in% c("dashed", "2")) "dashed" else "solid",
            lw = 1.0, label = ""
          )
        }
        next
      }

      if (geom_cls %in% c("GeomBar", "GeomCol", "GeomRect") &&
          all(c("xmin", "xmax", "ymin", "ymax") %in% colnames(ld))) {
        bars <- lapply(seq_len(nrow(ld)), function(k) {
          list(
            x = as.numeric(ld$xmin[k]), y = as.numeric(ld$ymin[k]),
            w = as.numeric(ld$xmax[k] - ld$xmin[k]), h = as.numeric(ld$ymax[k] - ld$ymin[k]),
            fill = .to_hex_safe(ld$fill[k], "#0072b2"),
            alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.9,
            stroke = .to_hex_safe(ld$colour[k], "#334155"),
            stroke_alpha = 0.25,
            meta = list()
          )
        })
        layers[[length(layers) + 1L]] <- list(
          type = "bar", id = sprintf("p%d_s%d", pi - 1L, s_idx),
          label = sprintf("Bars %d", s_idx + 1L),
          color = bars[[1]]$fill, label_col = NULL, bars = bars
        )
        s_idx <- s_idx + 1L
        total_points <- total_points + nrow(ld)
        next
      }

      if (geom_cls %in% c("GeomRibbon", "GeomArea") &&
          all(c("x", "ymin", "ymax") %in% colnames(ld))) {
        ok <- is.finite(ld$x) & is.finite(ld$ymin) & is.finite(ld$ymax)
        ld <- ld[ok, , drop = FALSE]
        if (nrow(ld) >= 2) {
          px <- c(as.numeric(ld$x), rev(as.numeric(ld$x)))
          py <- c(as.numeric(ld$ymin), rev(as.numeric(ld$ymax)))
          layers[[length(layers) + 1L]] <- list(
            type = "polygon", id = sprintf("p%d_s%d", pi - 1L, s_idx),
            label = sprintf("Ribbon %d", s_idx + 1L),
            fill = .to_hex_safe(ld$fill[1], "#0072b2"),
            fill_alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[1])) as.numeric(ld$alpha[1]) else 0.25,
            stroke = .to_hex_safe(ld$colour[1], "#0072b2"),
            stroke_alpha = 0.0,
            polygons = list(list(px, py))
          )
          s_idx <- s_idx + 1L
        }
        next
      }

      if (geom_cls %in% c("GeomLine", "GeomPath") && all(c("x", "y") %in% colnames(ld))) {
        grp_vals <- if ("group" %in% colnames(ld)) unique(ld$group) else 1
        for (gv in grp_vals) {
          sub <- if ("group" %in% colnames(ld)) ld[ld$group == gv, , drop = FALSE] else ld
          ok <- is.finite(sub$x) & is.finite(sub$y)
          sub <- sub[ok, , drop = FALSE]
          if (nrow(sub) == 0) next
          col_hex <- .to_hex_safe(sub$colour[1], "#0072b2")
          layers[[length(layers) + 1L]] <- list(
            type = "line", id = sprintf("p%d_s%d", pi - 1L, s_idx),
            label = sprintf("Series %d", s_idx + 1L),
            color = col_hex,
            alpha = if ("alpha" %in% colnames(sub) && !is.na(sub$alpha[1])) as.numeric(sub$alpha[1]) else 0.95,
            lw = if ("linewidth" %in% colnames(sub) && !is.na(sub$linewidth[1])) as.numeric(sub$linewidth[1]) * 1.4 else 1.5,
            ls = "solid", marker = "none", ms = 4.0,
            n = nrow(sub),
            x = .pack_f32_b64(sub$x), y = .pack_f32_b64(sub$y),
            label_col = NULL, meta = stats::setNames(list(), character(0))
          )
          s_idx <- s_idx + 1L
          total_points <- total_points + nrow(sub)
        }
        next
      }

      if (geom_cls %in% c("GeomPoint", "GeomJitter") && all(c("x", "y") %in% colnames(ld))) {
        ok <- is.finite(ld$x) & is.finite(ld$y)
        ld_ok <- ld[ok, , drop = FALSE]
        if (nrow(ld_ok) == 0) next
        cols_hex <- vapply(seq_len(nrow(ld_ok)), function(k) .to_hex_safe(ld_ok$colour[k], "#0072b2"), character(1))
        uniq_cols <- unique(cols_hex)
        alpha_v <- if ("alpha" %in% colnames(ld_ok) && any(!is.na(ld_ok$alpha))) stats::median(ld_ok$alpha, na.rm = TRUE) else 0.85
        color_spec <- if (length(uniq_cols) == 1) {
          list(mode = "single", hex = uniq_cols[1], alpha = as.numeric(alpha_v))
        } else {
          idx0 <- match(cols_hex, uniq_cols) - 1L
          list(mode = "palette", palette = as.list(uniq_cols), idx = .pack_u16_b64(idx0), alpha = as.numeric(alpha_v))
        }
        sz <- if ("size" %in% colnames(ld_ok) && !is.na(ld_ok$size[1])) max(2.0, min(10.0, as.numeric(ld_ok$size[1]) * 1.5)) else 3.2

        # Attach metadata columns when row counts match (single-panel or full data)
        meta_packed <- stats::setNames(list(), character(0))
        lbl_col <- NULL
        if (!is.null(meta_df) && nrow(meta_df) == nrow(ld)) {
          mdf <- meta_df[ok, , drop = FALSE]
          for (cn in colnames(mdf)) {
            v <- mdf[[cn]]
            if (is.numeric(v)) {
              entry <- .pack_f32_b64(v)
              entry$kind <- "num"
              meta_packed[[cn]] <- entry
            } else {
              sv <- ifelse(is.na(v), "", as.character(v))
              sv <- gsub("[\r\n]", " ", sv)
              u <- unique(sv)
              if (length(u) <= max(64L, as.integer(length(sv) * 0.35))) {
                entry <- .pack_u16_b64(match(sv, u) - 1L)
                entry$kind <- "cat"
                entry$dict <- as.list(u)
                meta_packed[[cn]] <- entry
              } else {
                raw_s <- charToRaw(paste(sv, collapse = "\n"))
                meta_packed[[cn]] <- list(kind = "str", b64 = jsonlite::base64_enc(raw_s), enc = "raw", n = length(sv))
              }
              if (is.null(lbl_col)) lbl_col <- cn
            }
          }
        }

        layers[[length(layers) + 1L]] <- list(
          type = "scatter", id = sprintf("p%d_s%d", pi - 1L, s_idx),
          label = sprintf("Points %d", s_idx + 1L),
          swatch = uniq_cols[1], hollow = FALSE, n = nrow(ld_ok),
          x = .pack_f32_b64(ld_ok$x), y = .pack_f32_b64(ld_ok$y),
          color = color_spec,
          radius = list(mode = "single", r = sz),
          label_col = lbl_col, meta = meta_packed
        )
        s_idx <- s_idx + 1L
        total_points <- total_points + nrow(ld_ok)
      }
    }

    x0 <- 0.08 + (c_idx - 1) * (cell_w + gap_x)
    y0 <- 0.10 + (max_row - r_idx) * (cell_h + gap_y)
    panels[[pi]] <- list(
      id = sprintf("panel_%d", pi - 1L),
      letter = if (pi <= length(panel_letters)) panel_letters[pi] else as.character(pi),
      title = p_title, xlabel = xlab, ylabel = ylab,
      bbox = I(c(round(x0, 4), round(y0, 4), round(cell_w, 4), round(cell_h, 4))),
      xlim = I(as.numeric(xlim)), ylim = I(as.numeric(ylim)),
      xscale = "linear", yscale = "linear",
      xticks = xticks, yticks = yticks,
      sharex = NULL, sharey = NULL,
      xgrid = TRUE, ygrid = TRUE,
      layers = layers, reflines = reflines, texts = list()
    )
  }

  list(
    schema = "lab-figure-interactive/v1",
    stem = stem,
    title = main_title,
    subtitle = plot$labels$subtitle %||% "",
    notes = notes %||% "",
    created_utc = format(Sys.time(), tz = "UTC", usetz = TRUE),
    figsize_in = I(c(width, height)),
    total_points = total_points,
    dropped_nonfinite = 0L,
    lod_threshold = 25000L,
    metadata = list(engine = "ggplot2 + lab-figure-format"),
    panels = panels,
    colorbars = list()
  )
}

`%||%` <- function(a, b) if (!is.null(a) && length(a) > 0 && !is.na(a[1])) a else b

save_figure_4fmt <- function(plot, stem, outdir = "figures", width = 7.2, height = 5.0,
                             dpi = 300, formats = c("png", "pdf", "svg", "html"),
                             data = NULL, title = NULL, notes = NULL,
                             igv = NULL,
                             python_bin = Sys.which("python3"), verbose = TRUE) {
  written <- character(0)
  for (fmt in formats) {
    sub_dir <- file.path(outdir, fmt)
    dir.create(sub_dir, showWarnings = FALSE, recursive = TRUE)
    out_path <- file.path(sub_dir, paste0(stem, ".", fmt))

    if (fmt == "png") {
      ggplot2::ggsave(out_path, plot, width = width, height = height, dpi = dpi, bg = "white")
      written <- c(written, out_path)
    } else if (fmt == "pdf") {
      ggplot2::ggsave(out_path, plot, width = width, height = height, bg = "white")
      written <- c(written, out_path)
    } else if (fmt == "svg") {
      if (requireNamespace("svglite", quietly = TRUE)) {
        ggplot2::ggsave(out_path, plot, width = width, height = height, device = svglite::svglite, bg = "white")
      } else {
        ggplot2::ggsave(out_path, plot, width = width, height = height, bg = "white")
      }
      written <- c(written, out_path)
    } else if (fmt == "html") {
      compiler <- file.path(.LAB_FIG_DIR, "interactive_html.py")
      if (nzchar(python_bin) && file.exists(compiler) && requireNamespace("jsonlite", quietly = TRUE)) {
        scene <- .extract_ggplot_scene(plot, stem, width, height, data = data, title = title, notes = notes)
        tmp_json <- tempfile(fileext = ".json")
        on.exit(unlink(tmp_json), add = TRUE)
        jsonlite::write_json(scene, tmp_json, auto_unbox = TRUE, digits = 6, null = "null")
        cli_args <- c(compiler, "--scene-json", tmp_json, "--out", out_path)
        if (is.list(igv)) {
          if (!is.null(igv$genome)) cli_args <- c(cli_args, "--igv-genome", as.character(igv$genome))
          if (!is.null(igv$manifest)) cli_args <- c(cli_args, "--igv-manifest", as.character(igv$manifest))
          if (!is.null(igv$server_url)) cli_args <- c(cli_args, "--igv-server", as.character(igv$server_url))
        }
        rc <- system2(python_bin, cli_args)
        if (rc != 0) stop("interactive_html.py failed with exit code ", rc)
        written <- c(written, out_path)
      } else if (requireNamespace("plotly", quietly = TRUE) && requireNamespace("htmlwidgets", quietly = TRUE)) {
        w <- plotly::toWebGL(plotly::ggplotly(plot))
        htmlwidgets::saveWidget(w, file = normalizePath(out_path, mustWork = FALSE), selfcontained = TRUE)
        written <- c(written, out_path)
      } else {
        stop("Cannot mint interactive HTML: need python3 + jsonlite (for interactive_html.py) or plotly + htmlwidgets.")
      }
    }
    if (verbose && file.exists(out_path)) {
      cat(sprintf("  wrote %s  (%.0f kB)\n", out_path, file.info(out_path)$size / 1000))
    }
  }
  invisible(written)
}
