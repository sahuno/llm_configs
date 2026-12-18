# ---------------------------------------------------------------------------
# lab_figure_format.R
# Author : Samuel Ahuno
# Purpose: 4-format (PNG, PDF, SVG, interactive HTML) export helper for R /
#          ggplot2 + patchwork figures using the shared lab-figure-format HTML5
#          Canvas engine (zero-CDN, memory-safe TypedArray packing, O(1) clicks).
#
# Usage:
#   source("~/projects/llm_configs/science-skills/lab-figure-format/lab_figure_format.R")
#   save_figure_4fmt(p, "volcano_all_contrasts", outdir = "results/run/figures",
#                    width = 7.2, height = 5.0, data = df)
# ---------------------------------------------------------------------------

.lab_fig_script_dir <- function() {
  frames <- sys.frames()
  for (i in rev(seq_along(frames))) {
    of <- frames[[i]]$ofile
    if (!is.null(of) && file.exists(of)) {
      return(dirname(normalizePath(of, mustWork = TRUE)))
    }
  }
  fallback <- file.path(Sys.getenv("HOME"), "projects", "llm_configs", "science-skills", "lab-figure-format")
  if (dir.exists(fallback)) return(normalizePath(fallback, mustWork = TRUE))
  getwd()
}

.LAB_FIG_DIR <- .lab_fig_script_dir()

`%||%` <- function(a, b) if (!is.null(a) && length(a) > 0 && !is.na(a[1])) a else b

.to_hex_safe <- function(col, fallback = "#0072b2") {
  if (is.null(col) || length(col) == 0 || is.na(col) || !nzchar(as.character(col))) return(fallback)
  s <- as.character(col)
  if (tolower(s) == "transparent") return(fallback)
  tryCatch({
    rgb_m <- grDevices::col2rgb(s)
    sprintf("#%02x%02x%02x", rgb_m[1, 1], rgb_m[2, 1], rgb_m[3, 1])
  }, error = function(e) fallback)
}

.norm_linetype <- function(lt) {
  if (is.null(lt) || length(lt) == 0 || is.na(lt)) return("solid")
  s <- tolower(as.character(lt))
  if (s %in% c("dashed", "2", "longdash", "5")) return("dashed")
  if (s %in% c("dotted", "3")) return("dotted")
  if (s %in% c("dotdash", "4", "twodash", "6")) return("dashdot")
  "solid"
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

.is_log10_axis <- function(axis_pp) {
  if (is.null(axis_pp) || is.null(axis_pp$scale)) return(FALSE)
  sc <- axis_pp$scale
  tname <- NULL
  if (!is.null(sc$trans) && !is.null(sc$trans$name)) tname <- sc$trans$name
  if (is.null(tname) && !is.null(sc$transformation) && !is.null(sc$transformation$name)) {
    tname <- sc$transformation$name
  }
  if (is.null(tname)) return(FALSE)
  grepl("log-?10", tolower(as.character(tname)))
}

.clean_tick_text <- function(s, max_len = 34L) {
  s <- gsub("[\r\n]+", " ", as.character(s))
  s <- trimws(s)
  ifelse(nchar(s) > max_len, paste0(substr(s, 1L, max_len - 1L), "\u2026"), s)
}

.extract_discrete_ticks <- function(axis_pp, max_len = 34L) {
  if (is.null(axis_pp) || is.null(axis_pp$scale)) return(NULL)
  if (!inherits(axis_pp$scale, "ScaleDiscrete")) return(NULL)
  br <- tryCatch(axis_pp$get_breaks(), error = function(e) NULL)
  lb <- tryCatch(axis_pp$get_labels(), error = function(e) NULL)
  if (is.null(br) || length(br) == 0 || is.null(lb) || length(lb) != length(br)) return(NULL)
  keep <- !is.na(br)
  br <- br[keep]
  lb <- lb[keep]
  if (length(br) == 0) return(NULL)
  pos <- tryCatch(as.numeric(axis_pp$scale$map(br)), error = function(e) as.numeric(seq_along(br)))
  if (length(pos) != length(br) || any(!is.finite(pos))) pos <- as.numeric(seq_along(br))
  list(
    pos = I(pos),
    labels = I(.clean_tick_text(lb, max_len = max_len)),
    full_labels = as.character(gsub("[\r\n]+", " ", lb))
  )
}

.lookup_tick_label <- function(val, ticks) {
  if (is.null(ticks) || is.null(ticks$pos) || length(ticks$pos) == 0 || !is.finite(val)) return(NULL)
  idx <- which.min(abs(as.numeric(ticks$pos) - as.numeric(val)))
  if (length(idx) == 1L && abs(as.numeric(ticks$pos)[idx] - as.numeric(val)) <= 0.45) {
    return(ticks$full_labels[idx])
  }
  NULL
}

.extract_color_legend_map <- function(b) {
  # Map hex color -> legend label from discrete fill/colour scales when available
  cmap <- list()
  scales_list <- tryCatch(b$plot$scales$scales, error = function(e) list())
  for (sc in scales_list) {
    if (!inherits(sc, "ScaleDiscrete")) next
    aess <- tryCatch(sc$aesthetics, error = function(e) character(0))
    if (!any(aess %in% c("fill", "colour", "color"))) next
    br <- tryCatch(sc$get_breaks(), error = function(e) NULL)
    lb <- tryCatch(sc$get_labels(), error = function(e) NULL)
    if (is.null(br) || length(br) == 0 || is.null(lb) || length(lb) != length(br)) next
    keep <- !is.na(br)
    br <- br[keep]
    lb <- lb[keep]
    cols <- tryCatch(sc$map(br), error = function(e) NULL)
    if (is.null(cols) || length(cols) != length(lb)) next
    for (k in seq_along(lb)) {
      hx <- tolower(.to_hex_safe(cols[k], ""))
      if (nzchar(hx) && is.null(cmap[[hx]])) {
        cmap[[hx]] <- gsub("[\r\n]+", " ", as.character(lb[k]))
      }
    }
  }
  cmap
}

.layer_aes_names <- function(plot, layer) {
  # Names of the aesthetics a layer maps to data (its own and, when inherited, the plot's)
  nm <- tryCatch(names(layer$mapping), error = function(e) character(0))
  if (isTRUE(layer$inherit.aes)) nm <- c(nm, tryCatch(names(plot$mapping), error = function(e) character(0)))
  unique(sub("^color$", "colour", nm))
}

.extract_continuous_colour_scale <- function(b) {
  # A continuous fill/colour scale whose guide is shown: what a colour bar needs
  # (limits, 32-step ramp, name). NULL when the plot has none.
  scales_list <- tryCatch(b$plot$scales$scales, error = function(e) list())
  for (sc in scales_list) {
    if (!inherits(sc, "ScaleContinuous")) next
    aess <- tryCatch(sc$aesthetics, error = function(e) character(0))
    hit <- intersect(aess, c("fill", "colour", "color"))
    if (length(hit) == 0) next
    if (identical(sc$guide, "none") || isFALSE(sc$guide)) next
    lim <- tryCatch(as.numeric(sc$get_limits()), error = function(e) NULL)
    if (is.null(lim) || length(lim) != 2 || any(!is.finite(lim)) || lim[1] == lim[2]) next
    cols <- tryCatch(sc$map(seq(lim[1], lim[2], length.out = 32L)), error = function(e) NULL)
    if (is.null(cols) || length(cols) != 32L) next
    nm <- tryCatch(sc$name, error = function(e) NULL)
    if (is.null(nm) || inherits(nm, "waiver") || !is.character(nm)) {
      nm <- NULL
      for (a in hit) if (is.null(nm) && is.character(b$plot$labels[[a]])) nm <- b$plot$labels[[a]]
    }
    inv <- tryCatch(sc$get_transformation()$inverse, error = function(e) NULL)
    if (is.null(inv)) inv <- tryCatch(sc$trans$inverse, error = function(e) identity)
    lim_data <- tryCatch(as.numeric(inv(lim)), error = function(e) lim)
    return(list(
      aesthetics = sub("^color$", "colour", hit),
      label = gsub("[\r\n]+", " ", nm %||% ""),
      vmin = lim_data[1], vmax = lim_data[2],
      ramp = I(vapply(cols, function(cc) .to_hex_safe(cc, "#888888"), character(1), USE.NAMES = FALSE))
    ))
  }
  NULL
}

.extract_size_legend <- function(b) {
  # Named point sizes (a discrete size scale with a shown guide) as legend keys
  out <- list()
  scales_list <- tryCatch(b$plot$scales$scales, error = function(e) list())
  for (sc in scales_list) {
    if (!inherits(sc, "ScaleDiscrete")) next
    aess <- tryCatch(sc$aesthetics, error = function(e) character(0))
    if (!("size" %in% aess)) next
    if (identical(sc$guide, "none") || isFALSE(sc$guide)) next
    br <- tryCatch(sc$get_breaks(), error = function(e) NULL)
    lb <- tryCatch(sc$get_labels(), error = function(e) NULL)
    if (is.null(br) || length(br) < 2 || is.null(lb) || length(lb) != length(br)) next
    keep <- !is.na(br)
    br <- br[keep]; lb <- lb[keep]
    sz <- tryCatch(as.numeric(sc$map(br)), error = function(e) NULL)
    if (is.null(sz) || length(sz) != length(lb) || any(!is.finite(sz))) next
    for (k in seq_along(lb)) {
      out[[length(out) + 1L]] <- list(
        label = gsub("[\r\n]+", " ", as.character(lb[k])), color = "#64748b", kind = "point",
        r = round(max(2.0, min(11.0, sz[k] * 1.45)), 2), key = TRUE
      )
    }
  }
  out
}

.strip_patchwork_leaf <- function(p) {
  leaf <- p
  class(leaf) <- setdiff(class(leaf), "patchwork")
  leaf$patches <- NULL
  leaf
}

.unwrap_wrapped_patch <- function(p) {
  if (!inherits(p, "wrapped_patch")) return(NULL)
  g <- attr(p, "grobs")
  if (is.null(g)) return(NULL)
  for (slot in c("panel", "plot", "full")) {
    cand <- g[[slot]]
    if (!is.null(cand) && (inherits(cand, "ggplot") || inherits(cand, "patchwork"))) {
      return(cand)
    }
  }
  NULL
}

.is_empty_plot <- function(p) {
  if (is.null(p) || !inherits(p, "ggplot")) return(TRUE)
  if (inherits(p, "plot_spacer")) return(TRUE)
  if (!is.null(.unwrap_wrapped_patch(p))) return(FALSE)
  length(p$layers) == 0 && (is.null(p$labels$title) || !nzchar(p$labels$title))
}

.parse_layout_weights <- function(w, n) {
  if (is.null(w) || length(w) == 0) return(rep(1.0, n))
  nums <- suppressWarnings(as.numeric(w))
  if (length(nums) == 0 || all(!is.finite(nums) | nums <= 0)) return(rep(1.0, n))
  nums[!is.finite(nums) | nums <= 0] <- 1.0
  rep_len(nums, n)
}

.flatten_patchwork <- function(plot, box = c(0.06, 0.08, 0.88, 0.84)) {
  # Returns list of list(plot = ggplot, box = c(x0, y0, w, h))
  if (!inherits(plot, "patchwork") || is.null(plot$patches)) {
    unwrapped <- .unwrap_wrapped_patch(plot)
    if (!is.null(unwrapped)) return(.flatten_patchwork(unwrapped, box = box))
    if (.is_empty_plot(plot)) return(list())
    return(list(list(plot = plot, box = box)))
  }

  children <- list()
  if (!is.null(plot$patches$plots) && length(plot$patches$plots) > 0) {
    children <- plot$patches$plots
  }
  leaf <- .strip_patchwork_leaf(plot)
  unwrapped_leaf <- .unwrap_wrapped_patch(leaf)
  if (!is.null(unwrapped_leaf)) {
    children[[length(children) + 1L]] <- unwrapped_leaf
  } else if (!.is_empty_plot(leaf)) {
    children[[length(children) + 1L]] <- leaf
  }
  n_ch <- length(children)
  if (n_ch == 0) return(list())
  if (n_ch == 1) return(.flatten_patchwork(children[[1L]], box = box))

  lay <- plot$patches$layout
  ncol_v <- if (!is.null(lay$ncol) && is.finite(lay$ncol) && lay$ncol > 0) as.integer(lay$ncol) else NULL
  nrow_v <- if (!is.null(lay$nrow) && is.finite(lay$nrow) && lay$nrow > 0) as.integer(lay$nrow) else NULL
  if (is.null(ncol_v) && is.null(nrow_v)) {
    dims <- ggplot2::wrap_dims(n_ch)
    nrow_v <- dims[1L]
    ncol_v <- dims[2L]
  } else if (is.null(ncol_v)) {
    ncol_v <- as.integer(ceiling(n_ch / nrow_v))
  } else if (is.null(nrow_v)) {
    nrow_v <- as.integer(ceiling(n_ch / ncol_v))
  }

  w_rel <- .parse_layout_weights(lay$widths, ncol_v)
  h_rel <- .parse_layout_weights(lay$heights, nrow_v)
  w_rel <- w_rel / sum(w_rel)
  h_rel <- h_rel / sum(h_rel)

  byrow <- if (!is.null(lay$byrow)) isTRUE(lay$byrow) else TRUE
  gap_x <- if (ncol_v > 1L) min(0.16, box[3L] * 0.20) else 0.0
  gap_y <- if (nrow_v > 1L) min(0.12, box[4L] * 0.16) else 0.0
  usable_w <- max(0.05, box[3L] - gap_x * (ncol_v - 1L))
  usable_h <- max(0.05, box[4L] - gap_y * (nrow_v - 1L))

  col_w <- usable_w * w_rel
  row_h <- usable_h * h_rel

  # Column x0 positions (left -> right)
  col_x0 <- numeric(ncol_v)
  cur_x <- box[1L]
  for (cc in seq_len(ncol_v)) {
    col_x0[cc] <- cur_x
    cur_x <- cur_x + col_w[cc] + gap_x
  }

  # Row y0 positions (top row r=1 sits at top of box; y=0 is bottom)
  row_y0 <- numeric(nrow_v)
  cur_top <- box[2L] + box[4L]
  for (rr in seq_len(nrow_v)) {
    cur_top <- cur_top - row_h[rr]
    row_y0[rr] <- cur_top
    cur_top <- cur_top - gap_y
  }

  out <- list()
  for (i in seq_len(n_ch)) {
    if (byrow) {
      rr <- ((i - 1L) %/% ncol_v) + 1L
      cc <- ((i - 1L) %% ncol_v) + 1L
    } else {
      cc <- ((i - 1L) %/% nrow_v) + 1L
      rr <- ((i - 1L) %% nrow_v) + 1L
    }
    rr <- min(rr, nrow_v)
    cc <- min(cc, ncol_v)
    sub_box <- c(col_x0[cc], row_y0[rr], col_w[cc], row_h[rr])
    out <- c(out, .flatten_patchwork(children[[i]], box = sub_box))
  }
  out
}

.pack_meta_df <- function(mdf) {
  meta_packed <- stats::setNames(list(), character(0))
  lbl_col <- NULL
  if (is.null(mdf) || !is.data.frame(mdf) || nrow(mdf) == 0) {
    return(list(meta = meta_packed, label_col = NULL))
  }
  for (cn in colnames(mdf)) {
    v <- mdf[[cn]]
    if (is.numeric(v) || is.integer(v)) {
      entry <- .pack_f32_b64(as.numeric(v))
      entry$kind <- "num"
      meta_packed[[cn]] <- entry
    } else {
      sv <- ifelse(is.na(v), "", as.character(v))
      sv <- gsub("[\r\n]+", " ", sv)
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
  list(meta = meta_packed, label_col = lbl_col)
}

.make_seg_layer <- function(panel_idx, s_idx, x1, y1, x2, y2, col_hex, alpha, lw, ls = "solid") {
  list(
    type = "line",
    id = sprintf("p%d_s%d", panel_idx, s_idx),
    label = "",
    has_label = FALSE,
    color = col_hex,
    alpha = round(alpha, 3),
    lw = max(0.6, min(4.0, lw)),
    ls = ls,
    marker = "none",
    ms = 0.0,
    n = 2L,
    x = .pack_f32_b64(c(x1, x2)),
    y = .pack_f32_b64(c(y1, y2)),
    label_col = NULL,
    link_keys = list(),
    meta = stats::setNames(list(), character(0))
  )
}

.extract_single_ggplot_panels <- function(plot, box, start_panel_idx, data = NULL) {
  b <- ggplot2::ggplot_build(plot)
  layout_df <- b$layout$layout
  n_panels <- nrow(layout_df)
  is_flip <- inherits(b$layout$coord, "CoordFlip")
  cmap <- .extract_color_legend_map(b)
  size_keys <- .extract_size_legend(b)
  # A colour scale gets a colour-bar key in the legend under its panel (no room is taken from the plot)
  cscale <- .extract_continuous_colour_scale(b)

  max_row <- max(layout_df$ROW)
  max_col <- max(layout_df$COL)
  gap_x <- if (max_col > 1L) min(0.045, box[3L] * 0.06) else 0.0
  gap_y <- if (max_row > 1L) min(0.08, box[4L] * 0.14) else 0.0
  cell_w <- max(0.04, (box[3L] - gap_x * (max_col - 1L)) / max_col)
  cell_h <- max(0.04, (box[4L] - gap_y * (max_row - 1L)) / max_row)

  raw_xlab <- plot$labels$x %||% ""
  raw_ylab <- plot$labels$y %||% ""
  xlab <- gsub("[\r\n]+", " ", if (is_flip) raw_ylab else raw_xlab)
  ylab <- gsub("[\r\n]+", " ", if (is_flip) raw_xlab else raw_ylab)
  # Strip leading "A. " / "B) " since interactive_html.py prepends sequential panel letters
  base_title <- sub("^[A-Za-z][.)]\\s+", "", trimws(gsub("[\r\n]+", " ", plot$labels$title %||% "")))

  meta_fallback <- if (!is.null(data) && is.data.frame(data)) {
    as.data.frame(data)
  } else if (is.data.frame(plot$data)) {
    as.data.frame(plot$data)
  } else {
    NULL
  }

  panels_out <- list()
  total_points <- 0L
  panel_letters <- LETTERS

  for (pi in seq_len(n_panels)) {
    global_pidx <- start_panel_idx + pi - 1L
    p_id <- layout_df$PANEL[pi]
    r_idx <- layout_df$ROW[pi]
    c_idx <- layout_df$COL[pi]
    pp <- b$layout$panel_params[[pi]]

    x_is_log <- .is_log10_axis(pp$x)
    y_is_log <- .is_log10_axis(pp$y)
    inv_x <- function(v) if (x_is_log) 10^as.numeric(v) else as.numeric(v)
    inv_y <- function(v) if (y_is_log) 10^as.numeric(v) else as.numeric(v)

    raw_xlim <- pp$x.range %||% c(0, 1)
    raw_ylim <- pp$y.range %||% c(0, 1)
    xlim <- inv_x(raw_xlim)
    ylim <- inv_y(raw_ylim)
    if (length(xlim) != 2 || any(!is.finite(xlim)) || xlim[1] == xlim[2]) xlim <- c(0, 1)
    if (length(ylim) != 2 || any(!is.finite(ylim)) || ylim[1] == ylim[2]) ylim <- c(0, 1)

    facet_cols <- setdiff(colnames(layout_df), c("PANEL", "ROW", "COL", "SCALE_X", "SCALE_Y", "COORD"))
    facet_lbl <- if (length(facet_cols) > 0 && n_panels > 1L) {
      paste(vapply(facet_cols, function(fc) gsub("[\r\n]+", " ", as.character(layout_df[[fc]][pi])), character(1)), collapse = " | ")
    } else ""

    # On faceted grids, put the concise facet strip label as the panel title so panels stay distinct and unclipped
    p_title <- if (nzchar(facet_lbl)) {
      facet_lbl
    } else {
      base_title
    }

    # Hide redundant y-axis labels/ticks on inner facet columns sharing the left column's y-scale
    hide_inner_y <- FALSE
    if (n_panels > 1L && c_idx > 1L && "SCALE_Y" %in% colnames(layout_df)) {
      left_rows <- which(layout_df$ROW == r_idx & layout_df$COL == 1L)
      if (length(left_rows) >= 1L && layout_df$SCALE_Y[pi] == layout_df$SCALE_Y[left_rows[1L]]) {
        hide_inner_y <- TRUE
      }
    }

    x_max_lbl <- if (cell_w < 0.25) 14L else if (cell_w < 0.45) 18L else 28L
    y_max_lbl <- if (box[1L] > 0.25) 26L else 32L
    xticks_raw <- .extract_discrete_ticks(pp$x, max_len = x_max_lbl)
    yticks_raw <- .extract_discrete_ticks(pp$y, max_len = y_max_lbl)
    # Full category names go to the viewer, which wraps or turns them to fit;
    # cutting them here with an ellipsis lost text the reader could not get back.
    xticks <- if (!is.null(xticks_raw)) list(pos = xticks_raw$pos, labels = I(xticks_raw$full_labels)) else NULL
    yticks <- if (hide_inner_y) {
      list(pos = I(numeric(0)), labels = I(character(0)))
    } else if (!is.null(yticks_raw)) {
      list(pos = yticks_raw$pos, labels = I(yticks_raw$full_labels))
    } else NULL
    panel_ylab <- if (hide_inner_y) "" else ylab

    # Map x/y from pre-coord ggplot_build data into final data-space coordinates
    map_xy <- function(xv, yv) {
      if (is_flip) {
        list(x = inv_x(yv), y = inv_y(xv))
      } else {
        list(x = inv_x(xv), y = inv_y(yv))
      }
    }
    map_box <- function(xmin_v, xmax_v, ymin_v, ymax_v) {
      if (is_flip) {
        list(
          x0 = inv_x(ymin_v), x1 = inv_x(ymax_v),
          y0 = inv_y(xmin_v), y1 = inv_y(xmax_v)
        )
      } else {
        list(
          x0 = inv_x(xmin_v), x1 = inv_x(xmax_v),
          y0 = inv_y(ymin_v), y1 = inv_y(ymax_v)
        )
      }
    }

    layers <- list()
    reflines <- list()
    texts_out <- list()
    s_idx <- 0L
    seg_budget <- 600L

    # Collect per-layer geom classes first; pre-index text labels to enrich bars/tiles
    for (li in seq_along(b$data)) {
      ld <- b$data[[li]]
      if (is.null(ld) || nrow(ld) == 0) next
      if ("PANEL" %in% colnames(ld)) {
        ld <- ld[as.character(ld$PANEL) == as.character(p_id), , drop = FALSE]
      }
      if (nrow(ld) == 0) next
      geom_cls <- class(plot$layers[[li]]$geom)[1]
      # does this layer take its colours from the continuous scale?
      layer_on_cscale <- !is.null(cscale) &&
        any(cscale$aesthetics %in% .layer_aes_names(plot, plot$layers[[li]]))

      layer_df_raw <- plot$layers[[li]]$data
      layer_df <- if (!is.null(layer_df_raw) && !inherits(layer_df_raw, "waiver") && is.data.frame(layer_df_raw)) {
        as.data.frame(layer_df_raw)
      } else {
        meta_fallback
      }

      # 1. Reference lines: GeomHline / GeomVline (deduplicated per panel)
      if (geom_cls == "GeomHline" && "yintercept" %in% colnames(ld)) {
        seen_r <- character(0)
        for (k in seq_len(nrow(ld))) {
          val <- if (is_flip) inv_x(ld$yintercept[k]) else inv_y(ld$yintercept[k])
          if (!is.finite(val)) next
          col_r <- .to_hex_safe(ld$colour[k], "#64748b")
          ls_r <- .norm_linetype(if ("linetype" %in% colnames(ld)) ld$linetype[k] else "solid")
          key_r <- sprintf("%s|%.6g|%s|%s", if (is_flip) "v" else "h", val, col_r, ls_r)
          if (key_r %in% seen_r) next
          seen_r <- c(seen_r, key_r)
          reflines[[length(reflines) + 1L]] <- list(
            orient = if (is_flip) "v" else "h",
            value = as.numeric(val),
            color = col_r,
            alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.85,
            ls = ls_r,
            lw = if ("linewidth" %in% colnames(ld) && !is.na(ld$linewidth[k])) max(0.8, as.numeric(ld$linewidth[k]) * 1.5) else 1.0,
            label = ""
          )
        }
        next
      }
      if (geom_cls == "GeomVline" && "xintercept" %in% colnames(ld)) {
        seen_r <- character(0)
        for (k in seq_len(nrow(ld))) {
          val <- if (is_flip) inv_y(ld$xintercept[k]) else inv_x(ld$xintercept[k])
          if (!is.finite(val)) next
          col_r <- .to_hex_safe(ld$colour[k], "#64748b")
          ls_r <- .norm_linetype(if ("linetype" %in% colnames(ld)) ld$linetype[k] else "solid")
          key_r <- sprintf("%s|%.6g|%s|%s", if (is_flip) "h" else "v", val, col_r, ls_r)
          if (key_r %in% seen_r) next
          seen_r <- c(seen_r, key_r)
          reflines[[length(reflines) + 1L]] <- list(
            orient = if (is_flip) "h" else "v",
            value = as.numeric(val),
            color = col_r,
            alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.85,
            ls = ls_r,
            lw = if ("linewidth" %in% colnames(ld) && !is.na(ld$linewidth[k])) max(0.8, as.numeric(ld$linewidth[k]) * 1.5) else 1.0,
            label = ""
          )
        }
        next
      }

      # 2. GeomAbline
      if (geom_cls == "GeomAbline" && all(c("slope", "intercept") %in% colnames(ld))) {
        for (k in seq_len(nrow(ld))) {
          sl <- as.numeric(ld$slope[k]); ic <- as.numeric(ld$intercept[k])
          if (!is.finite(sl) || !is.finite(ic)) next
          xs <- raw_xlim
          ys <- ic + sl * xs
          pts <- map_xy(xs, ys)
          if (all(is.finite(pts$x)) && all(is.finite(pts$y)) && seg_budget > 0L) {
            layers[[length(layers) + 1L]] <- .make_seg_layer(
              global_pidx, s_idx, pts$x[1], pts$y[1], pts$x[2], pts$y[2],
              .to_hex_safe(ld$colour[k], "#64748b"),
              if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.75,
              if ("linewidth" %in% colnames(ld) && !is.na(ld$linewidth[k])) as.numeric(ld$linewidth[k]) * 1.4 else 1.1,
              .norm_linetype(if ("linetype" %in% colnames(ld)) ld$linetype[k] else "dashed")
            )
            s_idx <- s_idx + 1L; seg_budget <- seg_budget - 1L
          }
        }
        next
      }

      # 3. Bars, Columns, Rectangles, and Heatmap Tiles
      if (geom_cls %in% c("GeomBar", "GeomCol", "GeomRect", "GeomTile") &&
          all(c("xmin", "xmax", "ymin", "ymax") %in% colnames(ld))) {
        bx <- map_box(ld$xmin, ld$xmax, ld$ymin, ld$ymax)
        ok <- is.finite(bx$x0) & is.finite(bx$x1) & is.finite(bx$y0) & is.finite(bx$y1)
        if (x_is_log) ok <- ok & bx$x0 > 0 & bx$x1 > 0
        if (y_is_log) ok <- ok & bx$y0 > 0 & bx$y1 > 0
        idx_ok <- which(ok)
        if (length(idx_ok) == 0) next

        # Group by fill color when discrete legend exists (not for continuous heatmaps)
        fills_hex <- vapply(idx_ok, function(k) .to_hex_safe(ld$fill[k], "#0072b2"), character(1))
        uniq_fills <- unique(fills_hex)
        do_group <- (geom_cls != "GeomTile") && (length(uniq_fills) > 1L) && (length(uniq_fills) <= 12L)
        grp_keys <- if (do_group) uniq_fills else "__all__"

        for (gk in grp_keys) {
          sel <- if (do_group) idx_ok[fills_hex == gk] else idx_ok
          bars <- lapply(sel, function(k) {
            x0 <- min(bx$x0[k], bx$x1[k]); x1 <- max(bx$x0[k], bx$x1[k])
            y0 <- min(bx$y0[k], bx$y1[k]); y1 <- max(bx$y0[k], bx$y1[k])
            cx <- (x0 + x1) / 2; cy <- (y0 + y1) / 2
            fhx <- .to_hex_safe(ld$fill[k], "#0072b2")
            meta <- list()
            xlbl <- .lookup_tick_label(cx, xticks_raw)
            ylbl <- .lookup_tick_label(cy, yticks_raw)
            if (!is.null(xlbl)) meta[[if (nzchar(xlab)) xlab else "x_category"]] <- xlbl
            if (!is.null(ylbl)) meta[[if (nzchar(ylab)) ylab else "y_category"]] <- ylbl
            leg_lbl <- cmap[[tolower(fhx)]]
            if (!is.null(leg_lbl)) meta[["series"]] <- leg_lbl
            if (geom_cls == "GeomTile") {
              meta[["x_center"]] <- round(cx, 4)
              meta[["y_center"]] <- round(cy, 4)
            } else {
              # Determine numeric bar value along the non-discrete axis
              if (!is.null(ylbl) && is.null(xlbl)) {
                val <- if (abs(x1) >= abs(x0)) x1 else x0
                meta[[if (nzchar(xlab)) xlab else "value"]] <- round(val, 4)
              } else {
                val <- if (abs(y1) >= abs(y0)) y1 else y0
                meta[[if (nzchar(ylab)) ylab else "value"]] <- round(val, 4)
              }
            }
            list(
              x = x0, y = y0, w = max(1e-9, x1 - x0), h = max(1e-9, y1 - y0),
              fill = fhx,
              alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.92,
              stroke = .to_hex_safe(ld$colour[k], "#ffffff"),
              stroke_alpha = if (geom_cls == "GeomTile") 0.85 else 0.35,
              meta = meta
            )
          })
          series_lbl <- if (do_group && !is.null(cmap[[tolower(gk)]])) {
            cmap[[tolower(gk)]]
          } else if (geom_cls == "GeomTile") {
            "Heatmap"
          } else if (length(uniq_fills) == 1L && !is.null(cmap[[tolower(uniq_fills[1])]])) {
            cmap[[tolower(uniq_fills[1])]]
          } else {
            sprintf("Bars %d", s_idx + 1L)
          }
          layers[[length(layers) + 1L]] <- list(
            type = "bar",
            id = sprintf("p%d_s%d", global_pidx, s_idx),
            label = series_lbl,
            has_label = (geom_cls != "GeomTile") && (do_group || !is.null(cmap[[tolower(bars[[1]]$fill)]])),
            color = bars[[1]]$fill,
            label_col = if (!is.null(xticks_raw)) (if (nzchar(xlab)) xlab else "x_category") else if (!is.null(yticks_raw)) (if (nzchar(ylab)) ylab else "y_category") else NULL,
            link_keys = list(),
            bars = bars
          )
          if (layer_on_cscale && "fill" %in% cscale$aesthetics) layers[[length(layers)]]$color_scale <- "continuous"
          s_idx <- s_idx + 1L
          total_points <- total_points + length(bars)
        }
        next
      }

      # 4. Boxplots (GeomBoxplot)
      if (geom_cls == "GeomBoxplot" &&
          all(c("xmin", "xmax", "lower", "middle", "upper", "ymin", "ymax") %in% colnames(ld))) {
        bx <- map_box(ld$xmin, ld$xmax, ld$lower, ld$upper)
        bars <- list()
        for (k in seq_len(nrow(ld))) {
          if (!all(is.finite(c(bx$x0[k], bx$x1[k], bx$y0[k], bx$y1[k])))) next
          x0 <- min(bx$x0[k], bx$x1[k]); x1 <- max(bx$x0[k], bx$x1[k])
          y0 <- min(bx$y0[k], bx$y1[k]); y1 <- max(bx$y0[k], bx$y1[k])
          fhx <- .to_hex_safe(ld$fill[k], "#94a3b8")
          chx <- .to_hex_safe(ld$colour[k], "#1e293b")
          al <- if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.45
          cx <- (x0 + x1) / 2; cy <- (y0 + y1) / 2
          meta <- list(
            min = round(as.numeric(if (is_flip) inv_x(ld$ymin[k]) else inv_y(ld$ymin[k])), 4),
            Q1 = round(as.numeric(if (is_flip) inv_x(ld$lower[k]) else inv_y(ld$lower[k])), 4),
            median = round(as.numeric(if (is_flip) inv_x(ld$middle[k]) else inv_y(ld$middle[k])), 4),
            Q3 = round(as.numeric(if (is_flip) inv_x(ld$upper[k]) else inv_y(ld$upper[k])), 4),
            max = round(as.numeric(if (is_flip) inv_x(ld$ymax[k]) else inv_y(ld$ymax[k])), 4)
          )
          xlbl <- .lookup_tick_label(cx, xticks_raw)
          ylbl <- .lookup_tick_label(cy, yticks_raw)
          if (!is.null(xlbl)) meta[["group"]] <- xlbl
          if (!is.null(ylbl)) meta[["group"]] <- ylbl
          bars[[length(bars) + 1L]] <- list(
            x = x0, y = y0, w = max(1e-9, x1 - x0), h = max(1e-9, y1 - y0),
            fill = fhx, alpha = al, stroke = chx, stroke_alpha = 0.9, meta = meta
          )
          # Median bar + whiskers
          if (seg_budget >= 3L) {
            m_pts <- map_xy(c(ld$xmin[k], ld$xmax[k]), c(ld$middle[k], ld$middle[k]))
            w1_pts <- map_xy(c(ld$x[k], ld$x[k]), c(ld$ymin[k], ld$lower[k]))
            w2_pts <- map_xy(c(ld$x[k], ld$x[k]), c(ld$upper[k], ld$ymax[k]))
            if (all(is.finite(c(m_pts$x, m_pts$y)))) {
              layers[[length(layers) + 1L]] <- .make_seg_layer(global_pidx, s_idx, m_pts$x[1], m_pts$y[1], m_pts$x[2], m_pts$y[2], chx, 0.95, 2.0)
              s_idx <- s_idx + 1L; seg_budget <- seg_budget - 1L
            }
            if (all(is.finite(c(w1_pts$x, w1_pts$y)))) {
              layers[[length(layers) + 1L]] <- .make_seg_layer(global_pidx, s_idx, w1_pts$x[1], w1_pts$y[1], w1_pts$x[2], w1_pts$y[2], chx, 0.85, 1.1)
              s_idx <- s_idx + 1L; seg_budget <- seg_budget - 1L
            }
            if (all(is.finite(c(w2_pts$x, w2_pts$y)))) {
              layers[[length(layers) + 1L]] <- .make_seg_layer(global_pidx, s_idx, w2_pts$x[1], w2_pts$y[1], w2_pts$x[2], w2_pts$y[2], chx, 0.85, 1.1)
              s_idx <- s_idx + 1L; seg_budget <- seg_budget - 1L
            }
          }
        }
        if (length(bars) > 0) {
          layers[[length(layers) + 1L]] <- list(
            type = "bar", id = sprintf("p%d_s%d", global_pidx, s_idx),
            label = "Boxplot", has_label = FALSE,
            color = bars[[1]]$fill, label_col = "group", link_keys = list(), bars = bars
          )
          s_idx <- s_idx + 1L
          total_points <- total_points + length(bars)
        }
        next
      }

      # 5. Errorbars, Linerange, Pointrange (vertical or horizontal)
      if (geom_cls %in% c("GeomErrorbar", "GeomErrorbarh", "GeomLinerange", "GeomPointrange")) {
        is_h_err <- (geom_cls == "GeomErrorbarh") ||
          ("flipped_aes" %in% colnames(ld) && isTRUE(ld$flipped_aes[1])) ||
          (all(c("xmin", "xmax", "y") %in% colnames(ld)) && !all(c("ymin", "ymax") %in% colnames(ld)))
        for (k in seq_len(nrow(ld))) {
          if (seg_budget <= 0L) break
          chx <- .to_hex_safe(ld$colour[k], "#334155")
          al <- if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.9
          lw <- if ("linewidth" %in% colnames(ld) && !is.na(ld$linewidth[k])) max(0.8, as.numeric(ld$linewidth[k]) * 1.6) else 1.2
          if (is_h_err && all(c("xmin", "xmax", "y") %in% colnames(ld))) {
            pts <- map_xy(c(ld$xmin[k], ld$xmax[k]), c(ld$y[k], ld$y[k]))
            if (all(is.finite(c(pts$x, pts$y)))) {
              layers[[length(layers) + 1L]] <- .make_seg_layer(global_pidx, s_idx, pts$x[1], pts$y[1], pts$x[2], pts$y[2], chx, al, lw)
              s_idx <- s_idx + 1L; seg_budget <- seg_budget - 1L
            }
          } else if (all(c("x", "ymin", "ymax") %in% colnames(ld))) {
            pts <- map_xy(c(ld$x[k], ld$x[k]), c(ld$ymin[k], ld$ymax[k]))
            if (all(is.finite(c(pts$x, pts$y)))) {
              layers[[length(layers) + 1L]] <- .make_seg_layer(global_pidx, s_idx, pts$x[1], pts$y[1], pts$x[2], pts$y[2], chx, al, lw)
              s_idx <- s_idx + 1L; seg_budget <- seg_budget - 1L
            }
          }
        }
        # Pointrange also carries a central scatter point
        if (geom_cls == "GeomPointrange" && all(c("x", "y") %in% colnames(ld))) {
          pts <- map_xy(ld$x, ld$y)
          ok <- is.finite(pts$x) & is.finite(pts$y)
          if (any(ok)) {
            cols_hex <- vapply(which(ok), function(k) .to_hex_safe(ld$colour[k], "#0072b2"), character(1))
            uniq_cols <- unique(cols_hex)
            cspec <- if (length(uniq_cols) == 1L) {
              list(mode = "single", hex = uniq_cols[1], alpha = 0.95)
            } else {
              list(mode = "palette", palette = as.list(uniq_cols), idx = .pack_u16_b64(match(cols_hex, uniq_cols) - 1L), alpha = 0.95)
            }
            layers[[length(layers) + 1L]] <- list(
              type = "scatter", id = sprintf("p%d_s%d", global_pidx, s_idx),
              label = sprintf("Points %d", s_idx + 1L), has_label = FALSE,
              swatch = uniq_cols[1], hollow = FALSE, n = sum(ok),
              x = .pack_f32_b64(pts$x[ok]), y = .pack_f32_b64(pts$y[ok]),
              color = cspec, radius = list(mode = "single", r = 4.0),
              label_col = NULL, link_keys = list(), meta = stats::setNames(list(), character(0))
            )
            s_idx <- s_idx + 1L; total_points <- total_points + sum(ok)
          }
        }
        next
      }

      # 6. Segments (GeomSegment — lollipop stems, CI bars, leader lines)
      if (geom_cls == "GeomSegment" && all(c("x", "y", "xend", "yend") %in% colnames(ld))) {
        for (k in seq_len(nrow(ld))) {
          if (seg_budget <= 0L) break
          pts <- map_xy(c(ld$x[k], ld$xend[k]), c(ld$y[k], ld$yend[k]))
          if (!all(is.finite(c(pts$x, pts$y)))) next
          chx <- .to_hex_safe(ld$colour[k], "#475569")
          al <- if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.85
          lw <- if ("linewidth" %in% colnames(ld) && !is.na(ld$linewidth[k])) max(0.8, as.numeric(ld$linewidth[k]) * 1.5) else 1.2
          ls <- .norm_linetype(if ("linetype" %in% colnames(ld)) ld$linetype[k] else "solid")
          layers[[length(layers) + 1L]] <- .make_seg_layer(global_pidx, s_idx, pts$x[1], pts$y[1], pts$x[2], pts$y[2], chx, al, lw, ls)
          s_idx <- s_idx + 1L; seg_budget <- seg_budget - 1L
        }
        next
      }

      # 7. Smoothers (GeomSmooth — CI ribbon + fitted curve)
      if (geom_cls == "GeomSmooth" && all(c("x", "y") %in% colnames(ld))) {
        grp_vals <- if ("group" %in% colnames(ld)) unique(ld$group) else 1
        for (gv in grp_vals) {
          sub <- if ("group" %in% colnames(ld)) ld[ld$group == gv, , drop = FALSE] else ld
          if (all(c("ymin", "ymax") %in% colnames(sub))) {
            ok_r <- is.finite(sub$x) & is.finite(sub$ymin) & is.finite(sub$ymax)
            sr <- sub[ok_r, , drop = FALSE]
            if (nrow(sr) >= 2) {
              p_lo <- map_xy(sr$x, sr$ymin)
              p_hi <- map_xy(rev(sr$x), rev(sr$ymax))
              layers[[length(layers) + 1L]] <- list(
                type = "polygon", id = sprintf("p%d_s%d", global_pidx, s_idx),
                label = "", has_label = FALSE,
                fill = .to_hex_safe(sr$fill[1], "#cbd5e1"),
                fill_alpha = if ("alpha" %in% colnames(sr) && !is.na(sr$alpha[1])) min(0.45, as.numeric(sr$alpha[1])) else 0.25,
                stroke = .to_hex_safe(sr$fill[1], "#cbd5e1"), stroke_alpha = 0.0,
                polygons = list(list(c(p_lo$x, p_hi$x), c(p_lo$y, p_hi$y)))
              )
              s_idx <- s_idx + 1L
            }
          }
          ok_l <- is.finite(sub$x) & is.finite(sub$y)
          sl <- sub[ok_l, , drop = FALSE]
          if (nrow(sl) >= 2) {
            pts <- map_xy(sl$x, sl$y)
            layers[[length(layers) + 1L]] <- list(
              type = "line", id = sprintf("p%d_s%d", global_pidx, s_idx),
              label = "Fit", has_label = FALSE,
              color = .to_hex_safe(sl$colour[1], "#334155"),
              alpha = 0.92,
              lw = if ("linewidth" %in% colnames(sl) && !is.na(sl$linewidth[1])) max(1.0, as.numeric(sl$linewidth[1]) * 1.6) else 1.5,
              ls = .norm_linetype(if ("linetype" %in% colnames(sl)) sl$linetype[1] else "solid"),
              marker = "none", ms = 0.0, n = length(pts$x),
              x = .pack_f32_b64(pts$x), y = .pack_f32_b64(pts$y),
              label_col = NULL, link_keys = list(), meta = stats::setNames(list(), character(0))
            )
            s_idx <- s_idx + 1L
          }
        }
        next
      }

      # 8. Ribbons & Areas
      if (geom_cls %in% c("GeomRibbon", "GeomArea", "GeomDensity") && all(c("x", "ymin", "ymax") %in% colnames(ld))) {
        grp_vals <- if ("group" %in% colnames(ld)) unique(ld$group) else 1
        for (gv in grp_vals) {
          sub <- if ("group" %in% colnames(ld)) ld[ld$group == gv, , drop = FALSE] else ld
          ok <- is.finite(sub$x) & is.finite(sub$ymin) & is.finite(sub$ymax)
          sub <- sub[ok, , drop = FALSE]
          if (nrow(sub) >= 2) {
            p_lo <- map_xy(sub$x, sub$ymin)
            p_hi <- map_xy(rev(sub$x), rev(sub$ymax))
            layers[[length(layers) + 1L]] <- list(
              type = "polygon", id = sprintf("p%d_s%d", global_pidx, s_idx),
              label = sprintf("Ribbon %d", s_idx + 1L), has_label = FALSE,
              fill = .to_hex_safe(sub$fill[1], "#0072b2"),
              fill_alpha = if ("alpha" %in% colnames(sub) && !is.na(sub$alpha[1])) as.numeric(sub$alpha[1]) else 0.25,
              stroke = .to_hex_safe(sub$colour[1], "#0072b2"), stroke_alpha = 0.0,
              polygons = list(list(c(p_lo$x, p_hi$x), c(p_lo$y, p_hi$y)))
            )
            s_idx <- s_idx + 1L
            # An area or density curve drawn with an outline: the outline is the named series
            out_col <- if ("colour" %in% colnames(sub)) sub$colour[1] else NA
            if (geom_cls %in% c("GeomArea", "GeomDensity") && !is.na(out_col)) {
              col_hex <- .to_hex_safe(out_col, "#0072b2")
              leg_lbl <- cmap[[tolower(col_hex)]] %||% cmap[[tolower(.to_hex_safe(sub$fill[1], ""))]]
              p_top <- map_xy(sub$x, sub$ymax)
              layers[[length(layers) + 1L]] <- list(
                type = "line", id = sprintf("p%d_s%d", global_pidx, s_idx),
                label = leg_lbl %||% sprintf("Series %d", s_idx + 1L),
                has_label = !is.null(leg_lbl),
                color = col_hex, alpha = 0.95,
                lw = if ("linewidth" %in% colnames(sub) && !is.na(sub$linewidth[1])) max(1.0, as.numeric(sub$linewidth[1]) * 1.6) else 1.6,
                ls = .norm_linetype(if ("linetype" %in% colnames(sub)) sub$linetype[1] else "solid"),
                marker = "none", ms = 4.0, n = length(p_top$x),
                x = .pack_f32_b64(p_top$x), y = .pack_f32_b64(p_top$y),
                label_col = NULL, link_keys = list(), meta = stats::setNames(list(), character(0))
              )
              s_idx <- s_idx + 1L
              total_points <- total_points + length(p_top$x)
            }
          }
        }
        next
      }

      # 9. Lines & Paths
      if (geom_cls %in% c("GeomLine", "GeomPath") && all(c("x", "y") %in% colnames(ld))) {
        grp_vals <- if ("group" %in% colnames(ld)) unique(ld$group) else 1
        for (gv in grp_vals) {
          sub <- if ("group" %in% colnames(ld)) ld[ld$group == gv, , drop = FALSE] else ld
          pts <- map_xy(sub$x, sub$y)
          ok <- is.finite(pts$x) & is.finite(pts$y)
          if (x_is_log) ok <- ok & pts$x > 0
          if (y_is_log) ok <- ok & pts$y > 0
          if (!any(ok)) next
          col_hex <- .to_hex_safe(sub$colour[1], "#0072b2")
          leg_lbl <- cmap[[tolower(col_hex)]]
          layers[[length(layers) + 1L]] <- list(
            type = "line", id = sprintf("p%d_s%d", global_pidx, s_idx),
            label = leg_lbl %||% sprintf("Series %d", s_idx + 1L),
            has_label = !is.null(leg_lbl),
            color = col_hex,
            alpha = if ("alpha" %in% colnames(sub) && !is.na(sub$alpha[1])) as.numeric(sub$alpha[1]) else 0.95,
            lw = if ("linewidth" %in% colnames(sub) && !is.na(sub$linewidth[1])) max(1.0, as.numeric(sub$linewidth[1]) * 1.6) else 1.6,
            ls = .norm_linetype(if ("linetype" %in% colnames(sub)) sub$linetype[1] else "solid"),
            marker = "none", ms = 4.0,
            n = sum(ok),
            x = .pack_f32_b64(pts$x[ok]), y = .pack_f32_b64(pts$y[ok]),
            label_col = NULL, link_keys = list(), meta = stats::setNames(list(), character(0))
          )
          s_idx <- s_idx + 1L
          total_points <- total_points + sum(ok)
        }
        next
      }

      # 10. Scatter / Jitter Points
      if (geom_cls %in% c("GeomPoint", "GeomJitter") && all(c("x", "y") %in% colnames(ld))) {
        pts <- map_xy(ld$x, ld$y)
        ok <- is.finite(pts$x) & is.finite(pts$y)
        if (x_is_log) ok <- ok & pts$x > 0
        if (y_is_log) ok <- ok & pts$y > 0
        if (!any(ok)) next
        ld_ok <- ld[ok, , drop = FALSE]
        xv <- pts$x[ok]; yv <- pts$y[ok]

        # Open shapes (0-14, and 21-25 drawn without a fill) are rings, not discs
        shp_v <- if ("shape" %in% colnames(ld_ok) && is.numeric(ld_ok$shape)) ld_ok$shape else rep(19, nrow(ld_ok))
        fill_na <- if ("fill" %in% colnames(ld_ok)) is.na(ld_ok$fill) else rep(TRUE, nrow(ld_ok))
        is_hollow <- all(is.finite(shp_v) & ((shp_v >= 0 & shp_v <= 14) | (shp_v >= 21 & shp_v <= 25 & fill_na)))

        # Resolve point fill/colour (handle filled shapes 21-25)
        cols_hex <- vapply(seq_len(nrow(ld_ok)), function(k) {
          shp <- if ("shape" %in% colnames(ld_ok) && is.numeric(ld_ok$shape[k])) ld_ok$shape[k] else 19
          if (is.finite(shp) && shp >= 21 && shp <= 25 && "fill" %in% colnames(ld_ok) && !is.na(ld_ok$fill[k])) {
            .to_hex_safe(ld_ok$fill[k], .to_hex_safe(ld_ok$colour[k], "#0072b2"))
          } else {
            .to_hex_safe(ld_ok$colour[k], "#0072b2")
          }
        }, character(1))
        uniq_cols <- unique(cols_hex)
        alpha_v <- if ("alpha" %in% colnames(ld_ok) && any(!is.na(ld_ok$alpha))) stats::median(ld_ok$alpha, na.rm = TRUE) else 0.88
        color_spec <- if (length(uniq_cols) == 1L) {
          list(mode = "single", hex = uniq_cols[1], alpha = as.numeric(alpha_v))
        } else {
          idx0 <- match(cols_hex, uniq_cols) - 1L
          list(mode = "palette", palette = as.list(uniq_cols), idx = .pack_u16_b64(idx0), alpha = as.numeric(alpha_v))
        }

        r_spec <- list(mode = "single", r = 3.6)
        if ("size" %in% colnames(ld_ok) && any(is.finite(ld_ok$size))) {
          sv <- ifelse(is.finite(ld_ok$size), pmax(2.0, pmin(11.0, as.numeric(ld_ok$size) * 1.45)), 3.6)
          if (length(unique(round(sv, 2))) == 1L) {
            r_spec <- list(mode = "single", r = round(sv[1], 2))
          } else {
            r_spec <- list(mode = "array", r = .pack_f32_b64(sv))
          }
        }

        # Attach metadata safely: 1:1 when single-group un-reordered, else always include tick/series labels
        mdf <- NULL
        n_groups <- if ("group" %in% colnames(ld)) length(unique(ld$group)) else 1L
        if (!is.null(layer_df) && nrow(layer_df) == nrow(ld) && n_panels == 1L && n_groups <= 1L) {
          mdf <- layer_df[ok, , drop = FALSE]
        } else {
          mcols <- list()
          if (!is.null(xticks_raw)) {
            xl <- vapply(xv, function(v) .lookup_tick_label(v, xticks_raw) %||% "", character(1))
            if (any(nzchar(xl))) mcols[[if (nzchar(xlab)) xlab else "x_category"]] <- xl
          }
          if (!is.null(yticks_raw)) {
            yl <- vapply(yv, function(v) .lookup_tick_label(v, yticks_raw) %||% "", character(1))
            if (any(nzchar(yl))) mcols[[if (nzchar(ylab)) ylab else "y_category"]] <- yl
          }
          sl <- vapply(cols_hex, function(hx) cmap[[tolower(hx)]] %||% "", character(1))
          if (any(nzchar(sl))) mcols[["series"]] <- sl
          if (length(mcols) > 0) mdf <- as.data.frame(mcols, stringsAsFactors = FALSE)
        }
        packed <- .pack_meta_df(mdf)

        leg_lbl <- if (length(uniq_cols) == 1L) cmap[[tolower(uniq_cols[1])]] else NULL
        layers[[length(layers) + 1L]] <- list(
          type = "scatter", id = sprintf("p%d_s%d", global_pidx, s_idx),
          label = leg_lbl %||% sprintf("Points %d", s_idx + 1L),
          has_label = !is.null(leg_lbl),
          swatch = uniq_cols[1], hollow = is_hollow, n = nrow(ld_ok),
          x = .pack_f32_b64(xv), y = .pack_f32_b64(yv),
          color = color_spec, radius = r_spec,
          label_col = packed$label_col, link_keys = list(), meta = packed$meta
        )
        if (layer_on_cscale && "colour" %in% cscale$aesthetics && length(uniq_cols) > 1L) {
          layers[[length(layers)]]$color_scale <- "continuous"
        }
        s_idx <- s_idx + 1L
        total_points <- total_points + nrow(ld_ok)
        next
      }

      # 11. In-plot text annotations (GeomText / GeomLabel / ggrepel)
      if (geom_cls %in% c("GeomText", "GeomLabel", "GeomTextRepel", "GeomLabelRepel") &&
          all(c("x", "y", "label") %in% colnames(ld))) {
        pts <- map_xy(ld$x, ld$y)
        n_txt <- min(nrow(ld), 120L)
        for (k in seq_len(n_txt)) {
          raw_t <- as.character(ld$label[k])
          if (is.na(raw_t) || !nzchar(trimws(raw_t))) next
          if (!is.finite(pts$x[k]) || !is.finite(pts$y[k])) next
          clean_t <- gsub("[\r\n]+", "\n", trimws(raw_t))  # keep the author's line breaks
          hj <- if ("hjust" %in% colnames(ld) && is.numeric(ld$hjust[k]) && is.finite(ld$hjust[k])) ld$hjust[k] else 0.5
          vj <- if ("vjust" %in% colnames(ld) && is.numeric(ld$vjust[k]) && is.finite(ld$vjust[k])) ld$vjust[k] else 0.5
          ha <- if (hj <= 0.25) "left" else if (hj >= 0.75) "right" else "center"
          va <- if (vj <= 0.25) "bottom" else if (vj >= 0.75) "top" else "middle"
          sz_mm <- if ("size" %in% colnames(ld) && is.finite(ld$size[k])) as.numeric(ld$size[k]) else 2.8
          sz_pt <- max(6.5, min(11.0, sz_mm * 2.6))
          ff <- if ("fontface" %in% colnames(ld) && !is.na(ld$fontface[k])) tolower(as.character(ld$fontface[k])) else "plain"
          ang <- if ("angle" %in% colnames(ld) && is.numeric(ld$angle[k]) && is.finite(ld$angle[k])) ld$angle[k] %% 360 else 0
          texts_out[[length(texts_out) + 1L]] <- list(
            text = clean_t,
            x = as.numeric(pts$x[k]),
            y = as.numeric(pts$y[k]),
            coord = "data",
            size = round(sz_pt, 1),
            color = .to_hex_safe(ld$colour[k], "#1e293b"),
            alpha = if ("alpha" %in% colnames(ld) && !is.na(ld$alpha[k])) as.numeric(ld$alpha[k]) else 0.95,
            italic = grepl("italic", ff),
            bold = grepl("bold", ff) || ff == "2",
            ha = ha,
            va = va
          )
          # upright text (angle = 90) stays upright; other angles are drawn level
          if (abs(ang - 90) < 1) texts_out[[length(texts_out)]]$angle <- 90
        }
        next
      }
    }

    # Enrich bar/tile metadata with any centered text label sitting inside the box (e.g. heatmap values)
    if (length(texts_out) > 0 && length(layers) > 0) {
      for (li in seq_along(layers)) {
        if (layers[[li]]$type != "bar") next
        for (bi in seq_along(layers[[li]]$bars)) {
          b_item <- layers[[li]]$bars[[bi]]
          for (t_item in texts_out) {
            if (t_item$x >= b_item$x - 1e-6 && t_item$x <= b_item$x + b_item$w + 1e-6 &&
                t_item$y >= b_item$y - 1e-6 && t_item$y <= b_item$y + b_item$h + 1e-6) {
              if (is.null(b_item$meta[["annotation"]])) {
                layers[[li]]$bars[[bi]]$meta[["annotation"]] <- t_item$text
              }
              break
            }
          }
        }
      }
    }

    x0 <- box[1L] + (c_idx - 1L) * (cell_w + gap_x)
    y0 <- box[2L] + (max_row - r_idx) * (cell_h + gap_y)
    panels_out[[pi]] <- list(
      id = sprintf("panel_%d", global_pidx),
      letter = if ((global_pidx + 1L) <= length(panel_letters)) panel_letters[global_pidx + 1L] else as.character(global_pidx + 1L),
      title = p_title,
      xlabel = xlab,
      ylabel = panel_ylab,
      bbox = I(c(round(x0, 4), round(y0, 4), round(cell_w, 4), round(cell_h, 4))),
      xlim = I(as.numeric(xlim)),
      ylim = I(as.numeric(ylim)),
      xscale = if (x_is_log) "log" else "linear",
      yscale = if (y_is_log) "log" else "linear",
      xticks = xticks,
      yticks = yticks,
      sharex = NULL,
      sharey = NULL,
      xgrid = TRUE,
      ygrid = TRUE,
      layers = layers,
      reflines = reflines,
      texts = texts_out
    )
    keys <- list()
    if (!is.null(cscale) && any(vapply(layers, function(l) identical(l$color_scale, "continuous"), logical(1)))) {
      keys[[1L]] <- list(
        label = if (nzchar(cscale$label)) cscale$label else "colour scale", kind = "ramp", key = TRUE,
        ramp = cscale$ramp, vmin = format(signif(cscale$vmin, 3)), vmax = format(signif(cscale$vmax, 3))
      )
    }
    if (length(size_keys) > 0 && any(vapply(layers, function(l) identical(l$type, "scatter"), logical(1)))) {
      keys <- c(keys, size_keys)
    }
    if (length(keys) > 0) panels_out[[pi]]$legend <- keys
  }

  list(panels = panels_out, total_points = total_points)
}

.extract_ggplot_scene <- function(plot, stem, width, height, data = NULL,
                                  title = NULL, subtitle = NULL, notes = NULL, legend_keys = NULL) {
  # Capture patchwork-level plot_annotation title/subtitle if present
  pw_title <- if (inherits(plot, "patchwork") && !is.null(plot$patches$annotation$title)) {
    plot$patches$annotation$title
  } else NULL
  pw_sub <- if (inherits(plot, "patchwork") && !is.null(plot$patches$annotation$subtitle)) {
    plot$patches$annotation$subtitle
  } else NULL

  sub_entries <- .flatten_patchwork(plot, box = c(0.06, 0.08, 0.88, 0.84))
  all_panels <- list()
  total_points <- 0L
  for (entry in sub_entries) {
    res <- .extract_single_ggplot_panels(
      entry$plot,
      box = entry$box,
      start_panel_idx = length(all_panels),
      data = if (length(sub_entries) == 1L) data else NULL
    )
    all_panels <- c(all_panels, res$panels)
    total_points <- total_points + res$total_points
  }
  # Keys the figure script names itself (a ring, a fitted line, a "*" mark ...), by panel letter
  if (is.list(legend_keys) && length(legend_keys) > 0) {
    letters_now <- vapply(all_panels, function(pp) as.character(pp$letter), character(1))
    for (lt in names(legend_keys)) {
      hit <- which(letters_now == lt)
      if (length(hit) != 1L) stop("legend_keys: no panel with letter '", lt, "' (panels: ", paste(letters_now, collapse = ", "), ")")
      for (e in legend_keys[[lt]]) {
        if (is.null(e$label) || !nzchar(e$label)) stop("legend_keys: every key needs a label")
        kind <- e$kind %||% "box"
        if (!kind %in% c("box", "line", "dash", "point", "ring", "glyph")) stop("legend_keys: unknown kind '", kind, "'")
        if (kind == "glyph" && (is.null(e$glyph) || !nzchar(e$glyph))) stop("legend_keys: a glyph key needs glyph = \"*\" or similar")
        if (kind != "glyph" && is.null(e$color)) stop("legend_keys: key '", e$label, "' needs a color")
        all_panels[[hit]]$legend[[length(all_panels[[hit]]$legend) + 1L]] <- list(
          label = as.character(e$label), kind = kind, key = TRUE,
          color = if (!is.null(e$color)) .to_hex_safe(e$color, "#64748b") else NULL,
          glyph = if (!is.null(e$glyph)) as.character(e$glyph) else NULL
        )
      }
    }
  }

  main_title <- gsub("[\r\n]+", " ", title %||% pw_title %||% plot$labels$title %||% gsub("_", " ", stem))
  main_sub <- gsub("[\r\n]+", " ", subtitle %||% pw_sub %||% plot$labels$subtitle %||% "")

  list(
    schema = "lab-figure-interactive/v1",
    stem = stem,
    title = main_title,
    subtitle = main_sub,
    notes = notes %||% "",
    created_utc = format(Sys.time(), tz = "UTC", usetz = TRUE),
    figsize_in = I(c(width, height)),
    total_points = total_points,
    dropped_nonfinite = 0L,
    lod_threshold = 25000L,
    link_keys = list(),
    lineage = list(upstream = list(), script = "", git_commit = "", linked_figures = list(), downstream = list()),
    entities = list(),
    metadata = list(engine = "ggplot2 + patchwork + lab-figure-format"),
    panels = all_panels,
    colorbars = list()
  )
}

.resolve_python_bin <- function(python_bin = Sys.which("python3")) {
  if (nzchar(python_bin) && file.exists(python_bin)) return(python_bin)
  r_env_py <- file.path(dirname(R.home()), "bin", "python3")
  if (file.exists(r_env_py)) return(r_env_py)
  ""
}

save_figure_4fmt <- function(plot, stem, outdir = "figures", width = 7.2, height = 5.0,
                             dpi = 300, formats = c("png", "pdf", "svg", "html"),
                             data = NULL, title = NULL, subtitle = NULL, notes = NULL,
                             igv = NULL, legend_keys = NULL,
                             python_bin = Sys.which("python3"), verbose = TRUE) {
  written <- character(0)
  python_bin <- .resolve_python_bin(python_bin)

  for (fmt in formats) {
    sub_dir <- file.path(outdir, fmt)
    dir.create(sub_dir, showWarnings = FALSE, recursive = TRUE)
    out_path <- file.path(sub_dir, paste0(stem, ".", fmt))

    if (fmt == "png") {
      ggplot2::ggsave(out_path, plot, width = width, height = height, dpi = dpi, bg = "white")
      written <- c(written, out_path)
    } else if (fmt == "pdf") {
      if (capabilities("cairo")) {
        ggplot2::ggsave(out_path, plot, width = width, height = height, device = grDevices::cairo_pdf, bg = "white")
      } else {
        ggplot2::ggsave(out_path, plot, width = width, height = height, bg = "white")
      }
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
        scene <- .extract_ggplot_scene(
          plot, stem, width, height,
          data = data, title = title, subtitle = subtitle, notes = notes, legend_keys = legend_keys
        )
        tmp_json <- tempfile(fileext = ".json")
        on.exit(unlink(tmp_json), add = TRUE)
        jsonlite::write_json(scene, tmp_json, auto_unbox = TRUE, digits = 6, null = "null")
        cli_args <- c(compiler, "--scene-json", tmp_json, "--out", out_path)
        if (is.list(igv)) {
          if (!is.null(igv$genome)) cli_args <- c(cli_args, "--igv-genome", as.character(igv$genome))
          if (!is.null(igv$manifest)) cli_args <- c(cli_args, "--igv-manifest", as.character(igv$manifest))
          if (!is.null(igv$config_path)) cli_args <- c(cli_args, "--igv-config", as.character(igv$config_path))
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
