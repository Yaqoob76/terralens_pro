"""
exporter.py : Export Results (PDF report, CSV statistics, PNG maps, GeoJSON features).
Supports custom polygon study-area geometry when provided.
"""
import csv
import io
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape

import methodology as meth
import viz
from cache import img_path

TOOL_DATASETS = {"timelapse": [0, 1], "change": [0, 1, 2, 4], "hazard": [0, 1, 2, 3, 4, 7], "air": [5, 6], "places": [7],
                 "validate": [8, 9, 10, 11, 12, 13]}


def _cell(v):
    return "" if v is None else v


def result_to_csv(result):
    buf = io.StringIO()
    w = csv.writer(buf)
    m, a = result.get("meta", {}), result.get("area", {})
    w.writerow(["TerraLens export"])
    w.writerow(["tool", result.get("tool")])
    w.writerow(["generated_at", m.get("generated_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")])
    w.writerow(["latitude", a.get("lat")]); w.writerow(["longitude", a.get("lon")]); w.writerow(["radius_km", a.get("radius")])
    w.writerow(["aoi_mode", "custom_polygon" if a.get("polygon") else "radius_square"])
    w.writerow(["study_area_km2", m.get("study_area_km2")])
    w.writerow(["year_1", (result.get("years") or [None, None])[0]]); w.writerow(["year_2", (result.get("years") or [None, None])[1]])
    w.writerow(["season", m.get("season")]); w.writerow(["satellite_source_mode", m.get("source_mode")])
    for s in result.get("sections", []):
        w.writerow([])
        w.writerow([f"SECTION: {s['title']}"])
        if s.get("kpis"):
            w.writerow(["Key figures"])
            w.writerow(["label", "value", "detail"])
            for k in s["kpis"]:
                w.writerow([k["label"], k["value"], _cell(k.get("sub"))])
        for t in s.get("tables", []):
            w.writerow([])
            w.writerow([f"TABLE: {t['title']}"])
            w.writerow(t["columns"])
            for r in t["rows"]:
                w.writerow([_cell(x) for x in r])
        for c in s.get("charts", []):
            w.writerow([])
            w.writerow([f"CHART DATA: {c['title']}" + (f" ({c['unit']})" if c.get("unit") else "")])
            w.writerow(["label"] + [d["label"] for d in c["datasets"]])
            for i, lab in enumerate(c["labels"]):
                w.writerow([lab] + [_cell(d["data"][i]) if i < len(d["data"]) else "" for d in c["datasets"]])
        if s.get("findings"):
            w.writerow([])
            w.writerow(["Findings"])
            for f in s["findings"]:
                w.writerow([re.sub(r"\*\*", "", f)])
    if result.get("notes"):
        w.writerow([]); w.writerow(["NOTES"])
        for n in result["notes"]:
            w.writerow([n])
    return "\ufeff" + buf.getvalue()


def places_from_result(result):
    seen, out = set(), []
    for s in result.get("sections", []):
        for p in s.get("panels", []):
            for m in p.get("markers", []):
                key = (round(m["lat"], 6), round(m["lon"], 6), m.get("label"))
                if key not in seen:
                    seen.add(key)
                    out.append(dict(m, section=s["title"]))
    return out


def places_csv(result):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["name", "category", "status", "latitude", "longitude", "section"])
    for m in places_from_result(result):
        w.writerow([m.get("label", ""), m.get("cat", ""), m.get("status", ""), f"{m['lat']:.6f}", f"{m['lon']:.6f}", m["section"]])
    return "\ufeff" + out.getvalue()


def result_to_geojson(result):
    a = result["area"]
    (s, w), (n, e) = a["bounds"]
    geom = a.get("polygon") or {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}
    feats = [{"type": "Feature", "geometry": geom,
              "properties": {"kind": "study_area", "centre_lat": a["lat"], "centre_lon": a["lon"], "radius_km": a["radius"],
                             "custom_polygon": bool(a.get("polygon")),
                             "aoi_mode": result.get("meta", {}).get(
                                 "aoi_mode", "custom_polygon" if a.get("polygon") else "radius_square"),
                             "years": result.get("years"), "tool": result.get("tool")}}]
    for m in places_from_result(result):
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [m["lon"], m["lat"]]},
                      "properties": {"kind": "place", "name": m.get("label"), "category": m.get("cat"),
                                     "status": m.get("status"), "section": m["section"]}})
    return {"type": "FeatureCollection", "name": "terralens_" + str(result.get("tool")), "crs_note": "EPSG:4326 (lon, lat)",
            "features": feats}


def panel_png(result, section_id, panel_index, width=1200):
    for s in result.get("sections", []):
        if s["id"] == section_id:
            if not 0 <= panel_index < len(s["panels"]):
                raise IndexError("This section has no such map.")
            p = s["panels"][panel_index]
            leg = result.get("legends", {}).get(p.get("legend")) if p.get("legend") else None
            return viz.compose_map(img_path(p["base"]) if p.get("base") else None,
                                   img_path(p["overlay"]) if p.get("overlay") else None,
                                   p["title"], p.get("sub") or "", leg, p.get("markers"), result["area"]["bounds"], width), p["title"]
    raise KeyError("No such section in this result.")


def _t(text):
    t = escape(str(text))
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return t.encode("cp1252", "replace").decode("cp1252")


def _chart_png(c):
    import importlib
    try:
        matplotlib = importlib.import_module("matplotlib")
        matplotlib.use("Agg")
        plt = importlib.import_module("matplotlib.pyplot")
    except (ImportError, ModuleNotFoundError) as exc:
        raise RuntimeError("Chart export requires the optional 'matplotlib' package.") from exc

    fig, ax = plt.subplots(figsize=(6.4, 3.0), dpi=150)
    labels, ds = [str(x) for x in c["labels"]], c["datasets"]
    n = len(ds)
    nan = float("nan")
    if c["type"] == "line":
        for d in ds:
            ax.plot(labels, [nan if v is None else v for v in d["data"]], marker="o", ms=3, lw=1.6, label=d["label"], color=d.get("color") if isinstance(d.get("color"), str) else None)
        ax.tick_params(axis="x", labelrotation=45 if len(labels) > 8 else 0)
        step = max(1, len(labels) // 12)
        ax.set_xticks(range(0, len(labels), step))
        ax.set_xticklabels(labels[::step])
    else:
        horiz, stacked = c.get("horizontal"), c.get("stacked")
        idx = range(len(labels))
        bw = 0.8 if stacked or n == 1 else 0.8 / n
        base = [0.0] * len(labels)
        for k, d in enumerate(ds):
            vals = [0 if v is None else v for v in d["data"]]
            col = d.get("color")
            pos = [i if (stacked or n == 1) else i - 0.4 + bw * (k + 0.5) for i in idx]
            kw = dict(color=col if col else None, label=d["label"] if n > 1 else None)
            if horiz:
                ax.barh(pos, vals, bw, left=base if stacked else None, **kw)
            else:
                ax.bar(pos, vals, bw, bottom=base if stacked else None, **kw)
            if stacked:
                base = [b + v for b, v in zip(base, vals)]
        (ax.set_yticks if horiz else ax.set_xticks)(list(idx))
        (ax.set_yticklabels if horiz else ax.set_xticklabels)(labels, fontsize=7, rotation=0 if horiz or len(labels) < 5 else 30, ha="right" if not horiz and len(labels) >= 5 else "center")
    ax.set_title(c["title"], fontsize=9, loc="left")
    if c.get("unit"):
        (ax.set_xlabel if c.get("type") == "bar" and c.get("horizontal") else ax.set_ylabel)(c["unit"], fontsize=8)
    ax.tick_params(labelsize=7)
    ax.grid(alpha=0.25)
    if n > 1:
        ax.legend(fontsize=7, frameon=False)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def build_pdf(result, title=None, max_rows=60):
    import importlib
    try:
        colors = importlib.import_module("reportlab.lib.colors")
        enums = importlib.import_module("reportlab.lib.enums")
        pagesizes = importlib.import_module("reportlab.lib.pagesizes")
        styles = importlib.import_module("reportlab.lib.styles")
        units = importlib.import_module("reportlab.lib.units")
        platypus = importlib.import_module("reportlab.platypus")
    except (ImportError, ModuleNotFoundError) as exc:
        raise RuntimeError("PDF export requires the optional 'reportlab' package.") from exc

    TA_LEFT = enums.TA_LEFT
    A4 = pagesizes.A4
    ParagraphStyle = styles.ParagraphStyle
    getSampleStyleSheet = styles.getSampleStyleSheet
    cm = units.cm
    Image = platypus.Image
    PageBreak = platypus.PageBreak
    Paragraph = platypus.Paragraph
    SimpleDocTemplate = platypus.SimpleDocTemplate
    Spacer = platypus.Spacer
    Table = platypus.Table
    TableStyle = platypus.TableStyle

    ss = getSampleStyleSheet()
    H1 = ParagraphStyle("H1", parent=ss["Heading1"], fontSize=17, spaceAfter=6, textColor=colors.HexColor("#0b3d3a"))
    H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontSize=13, spaceBefore=10, spaceAfter=4, textColor=colors.HexColor("#0b3d3a"))
    H3 = ParagraphStyle("H3", parent=ss["Heading3"], fontSize=10.5, spaceBefore=6, spaceAfter=3)
    B = ParagraphStyle("B", parent=ss["BodyText"], fontSize=9, leading=12, alignment=TA_LEFT)
    S = ParagraphStyle("S", parent=B, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#444444"))
    C = ParagraphStyle("C", parent=B, fontSize=7.5, leading=9)
    W = A4[0] - 3.6 * cm

    def tbl(columns, rows, widths=None, head="#0f766e"):
        data = [[Paragraph(f"<b>{_t(c)}</b>", C) for c in columns]] + [[Paragraph(_t("" if v is None else v), C) for v in r] for r in rows]
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(head)), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#b8c2cc")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f6f8")]),
                               ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        for c in data[0]:
            c.style = ParagraphStyle("hd", parent=C, textColor=colors.white)
        return t

    m, a, tool = result.get("meta", {}), result.get("area", {}), result.get("tool", "")
    secs = result.get("sections", [])
    val = [s for s in secs if s["id"].startswith("validation")]
    main = [s for s in secs if not s["id"].startswith("validation")]
    story = [Paragraph("TerraLens Pro", ParagraphStyle("brand", parent=H1, fontSize=11, textColor=colors.HexColor("#0f766e"))),
             Paragraph(_t(title or f"Analysis report: {meth.TOOLS.get(tool, (tool,))[0]}"), H1)]
    yrs = result.get("years") or ["-", "-"]

    extent_str = (f"custom polygon ({m.get('study_area_km2', 0):.2f} km2)" if a.get("polygon")
                  else f"square of +/-{a.get('radius')} km (about {m.get('study_area_km2', 0):.0f} km2)")
    story += [Paragraph("1. Project information", H2),
              tbl(["Item", "Value"], [["Software", f"TerraLens {m.get('version', '')} (Earth Change Explorer)"],
                                      ["Report generated", (m.get("generated_at") or "").replace("T", " ").replace("+00:00", " UTC")],
                                      ["Analysis", meth.TOOLS.get(tool, (tool, ""))[0]]], [4 * cm, W - 4 * cm]),
              Paragraph("2. Study area", H2),
              tbl(["Item", "Value"], [["Centre", f"latitude {a.get('lat', 0):.5f}, longitude {a.get('lon', 0):.5f}"],
                                      ["Extent", extent_str],
                                      ["Bounding box (S, W, N, E)", ", ".join(f"{x:.4f}" for x in (a['bounds'][0] + a['bounds'][1])) if a.get("bounds") else "-"]],
                  [4 * cm, W - 4 * cm]),
              Paragraph("3. Analysis period", H2),
              tbl(["Item", "Value"], [["Years", f"{yrs[0]} - {yrs[1]}"], ["Season", m.get("season", "-")],
                                      ["Satellite source mode", m.get("source_mode", "-")]], [4 * cm, W - 4 * cm]),
              Paragraph("4. Satellite and dataset information", H2)]
    if m.get("sensors"):
        story.append(Paragraph("Satellites used: " + _t("; ".join(f"{y}: {s}" for y, s in m["sensors"].items())), B))
    cons = m.get("consistency")
    if cons and cons.get("warnings"):
        for wtxt in cons["warnings"]:
            story.append(Paragraph("Consistency warning: " + _t(wtxt), B))
    idxs = TOOL_DATASETS.get(tool, list(range(len(meth.DATASETS))))
    story += [Spacer(1, 4), tbl(["Dataset", "Id", "Resolution", "Period", "Used for"], [list(meth.DATASETS[i]) for i in idxs if i < len(meth.DATASETS)],
                                [3.6 * cm, 4.2 * cm, 2.6 * cm, 2.6 * cm, W - 13 * cm])]

    story += [Paragraph("5. Methodology", H2), Paragraph(_t(meth.TOOLS.get(tool, ("", ""))[1]), B)]
    if tool in ("timelapse", "change", "hazard"):
        story += [Spacer(1, 3), Paragraph("<b>Image masking.</b> " + _t(meth.MASKING), B)]

    def render_section(s, num):
        out = [Paragraph(f"{num} {_t(s['title'])}", H2)]
        if s.get("kpis"):
            out.append(tbl(["Measure", "Value", "Detail"], [[k["label"], k["value"], k.get("sub") or ""] for k in s["kpis"]],
                           [6 * cm, 3.6 * cm, W - 9.6 * cm]))
        for f in s.get("findings", []):
            out += [Spacer(1, 3), Paragraph(_t(f), B)]
        panels = s.get("panels", [])
        if panels:
            out.append(Paragraph("Maps", H3))
            cells = []
            for pnl in panels:
                try:
                    leg = result.get("legends", {}).get(pnl.get("legend")) if pnl.get("legend") else None
                    png = viz.compose_map(img_path(pnl["base"]) if pnl.get("base") else None,
                                          img_path(pnl["overlay"]) if pnl.get("overlay") else None,
                                          pnl["title"], pnl.get("sub") or "", leg, pnl.get("markers"), a.get("bounds"), 900)
                    img = Image(io.BytesIO(png), width=W / 2 - 4, height=(W / 2 - 4) * 0.72)
                    img.hAlign = "CENTER"
                    cells.append(img)
                except Exception:
                    cells.append(Paragraph(_t(f"(map '{pnl['title']}' unavailable)"), S))
            rows = [cells[i:i + 2] + [""] * (2 - len(cells[i:i + 2])) for i in range(0, len(cells), 2)]
            out.append(Table(rows, colWidths=[W / 2, W / 2], style=[("VALIGN", (0, 0), (-1, -1), "TOP")]))
        for c in s.get("charts", []):
            try:
                out.append(Image(io.BytesIO(_chart_png(c)), width=W * 0.92, height=W * 0.92 * 3.0 / 6.4))
            except Exception as e:
                out.append(Paragraph(_t(f"(chart '{c['title']}' unavailable: {e})"), S))
        for t in s.get("tables", []):
            rows = t["rows"][:max_rows]
            out += [Paragraph(_t(t["title"]), H3), tbl(t["columns"], rows)]
            if len(t["rows"]) > max_rows:
                out.append(Paragraph(f"Showing the first {max_rows} of {len(t['rows'])} rows. The CSV export has all rows.", S))
        for n in s.get("notes", []):
            out.append(Paragraph("Note: " + _t(n), S))
        return out

    story.append(PageBreak())
    story.append(Paragraph("6. Results: maps, statistics and charts", H1))
    for i, s in enumerate(main, 1):
        story += render_section(s, f"6.{i}")
    story.append(Paragraph("7. Validation results", H2 if not val else H1))
    if val:
        for i, s in enumerate(val, 1):
            story += render_section(s, f"7.{i}")
    else:
        story.append(Paragraph("No validation was run with this analysis, so the accuracy of these maps is <b>not</b> documented here. "
                               "Run Scientific Validation in TerraLens and export again to include real accuracy measurements. "
                               "TerraLens does not display accuracy figures that were not measured against independent reference data.", B))

    story.append(Paragraph("8. Limitations", H2))
    lim = list(meth.LIMITATIONS["general"])
    for s in secs:
        for x in meth.limits_for(s["id"]):
            if x not in lim:
                lim.append(x)
    for x in lim:
        story.append(Paragraph("- " + _t(x), B))
    if result.get("notes"):
        story.append(Paragraph("Run notes", H3))
        for x in result["notes"]:
            story.append(Paragraph("- " + _t(x), S))
    story.append(Paragraph("9. References", H2))
    for r in meth.REFERENCES:
        story.append(Paragraph(_t(r), S))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(1.8 * cm, 1.0 * cm, "TerraLens Pro - screening-level results from public satellite and model data. See Limitations.")
        canvas.drawRightString(A4[0] - 1.8 * cm, 1.0 * cm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.6 * cm, bottomMargin=1.6 * cm,
                      title=title or "TerraLens Pro report", author="TerraLens Pro").build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
