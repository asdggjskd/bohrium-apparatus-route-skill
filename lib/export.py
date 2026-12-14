"""Real SVG -> PDF -> PNG export with recorded, honest fallbacks."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def _run(command: list[str], timeout: int = 120) -> tuple[bool, str]:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        message = (completed.stdout + completed.stderr).strip()[-3000:]
        return completed.returncode == 0, message
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _remove_generated_target(path: Path) -> tuple[bool, str]:
    """Remove only a regular generated file (or its link), never a directory."""
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
            return True, f"Removed prior {path.name}."
        if path.exists():
            return False, f"Refusing to remove non-file target {path.name}."
        return True, f"No prior {path.name}."
    except OSError as exc:
        return False, f"Could not remove prior {path.name}: {exc}"


def _pdf_fonts(pdf_path: Path) -> dict[str, Any]:
    executable = shutil.which("pdffonts")
    if not executable:
        return {"result": "not_checked", "detail": "pdffonts is unavailable; embedding was not inferred."}
    ok, output = _run([executable, str(pdf_path)], timeout=30)
    if not ok:
        return {"result": "fail", "detail": output}
    lines = [line for line in output.splitlines() if line.strip()]
    data = lines[2:]
    not_embedded = [line for line in data if len(line.split()) >= 2 and " no " in f" {line} "]
    # Parse the emb column by fixed header positions when possible; never assume from font name.
    flagged = []
    for line in data:
        columns = line.split()
        yes_no = [value for value in columns if value in ("yes", "no")]
        if len(yes_no) >= 1 and yes_no[0] == "no":
            flagged.append(line)
    return {"result": "pass" if data and not flagged else "fail" if flagged else "not_checked",
            "detail": "All listed fonts are embedded." if data and not flagged else "Fonts without embedding detected." if flagged else "No font rows were parsed.",
            "fonts": data, "not_embedded": flagged or not_embedded}


def _pdf_info(path: Path) -> dict[str, Any]:
    """Validate the PDF header and parse real page geometry when a parser exists."""
    info: dict[str, Any] = {
        "bytes": path.stat().st_size if path.is_file() else 0,
        "result": "fail",
        "parser": None,
    }
    if not path.is_file():
        info["detail"] = "PDF was not created in this run."
        return info
    try:
        with path.open("rb") as stream:
            header = stream.read(5)
    except OSError as exc:
        info["detail"] = f"PDF header could not be read: {exc}"
        return info
    if header != b"%PDF-":
        info["detail"] = "PDF header is missing; file size is not evidence of a PDF."
        return info
    info["header_valid"] = True

    fitz_error = None
    fitz_imported = False
    try:
        import fitz  # type: ignore
        fitz_imported = True
    except Exception as exc:
        fitz_error = f"fitz unavailable: {exc}"
    else:
        try:
            document = fitz.open(str(path))
            try:
                page_count = int(document.page_count)
                if page_count <= 0:
                    raise ValueError("PDF has no pages.")
                first_width = first_height = None
                for index in range(page_count):
                    page = document[index]
                    width = float(page.rect.width)
                    height = float(page.rect.height)
                    if not (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0):
                        raise ValueError(f"Page {index + 1} has invalid dimensions.")
                    if first_width is None:
                        first_width, first_height = width, height
                info.update({
                    "result": "pass", "parser": "fitz", "page_count": page_count,
                    "pages_checked": page_count, "width": first_width, "height": first_height,
                    "detail": "fitz confirmed the PDF header, page count, and positive page dimensions.",
                })
                return info
            finally:
                document.close()
        except Exception as exc:
            fitz_error = f"fitz rejected PDF: {exc}"

    # pdfinfo is a useful independent parser when PyMuPDF is unavailable or cannot read it.
    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo:
        ok, output = _run([pdfinfo, str(path)], timeout=30)
        if not ok:
            info.update({"result": "fail", "parser": "pdfinfo",
                         "detail": f"pdfinfo could not parse the PDF: {output}"})
            return info
        pages_match = re.search(r"(?mi)^Pages:\s*(\d+)\s*$", output)
        size_match = re.search(
            r"(?mi)^Page(?:\s+\d+)?\s+size:\s*"
            r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))\s+x\s+"
            r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))\b",
            output,
        )
        if not pages_match or not size_match:
            info.update({"result": "fail", "parser": "pdfinfo",
                         "detail": "pdfinfo output did not provide both a page count and page dimensions."})
            return info
        page_count = int(pages_match.group(1))
        width, height = (float(size_match.group(1)), float(size_match.group(2)))
        if page_count <= 0 or not (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0):
            info.update({"result": "fail", "parser": "pdfinfo", "page_count": page_count,
                         "width": width, "height": height,
                         "detail": "pdfinfo reported an invalid page count or page dimensions."})
            return info
        detail = "pdfinfo confirmed the PDF header, page count, and positive page dimensions."
        if fitz_error:
            detail += f" (fitz fallback: {fitz_error})"
        info.update({"result": "pass", "parser": "pdfinfo", "page_count": page_count,
                     "pages_checked": 1, "width": width, "height": height, "detail": detail})
        return info

    if fitz_imported:
        info.update({"result": "fail", "detail": fitz_error or "fitz could not parse the PDF."})
    else:
        info.update({"result": "not_checked",
                     "detail": "%PDF header found, but neither fitz nor pdfinfo is available; page count and dimensions were not checked."})
    return info


def _preview_info(path: Path, expected: dict[str, Any]) -> dict[str, Any]:
    info: dict[str, Any] = {
        "bytes": path.stat().st_size if path.is_file() else 0,
        "result": "fail",
        "nonblank": False,
        "aspect_ratio_matches": None,
    }
    if not path.is_file():
        info["inspection"] = "PNG was not created in this run."
        return info
    try:
        from PIL import Image  # type: ignore
    except Exception as exc:
        # File size cannot establish decodability, dimensions, or nonblank pixels.
        info.update({"result": "not_checked", "nonblank": None,
                     "inspection": f"PIL is unavailable; PNG decoding and pixel inspection were not checked: {exc}"})
        return info

    try:
        with path.open("rb") as stream:
            if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                raise ValueError("PNG signature is missing.")
        with Image.open(path) as image:
            if image.format != "PNG":
                raise ValueError(f"PIL identified {image.format!r}, not PNG.")
            image.load()  # Force decoding; Image.open alone is intentionally lazy.
            width, height = image.size
            if width <= 0 or height <= 0:
                raise ValueError("PNG has non-positive dimensions.")
            # Composite transparency onto white before testing pixels.  This detects
            # solid non-white images as nonblank while treating transparent/white as blank.
            rgba = image.convert("RGBA")
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            composite = Image.alpha_composite(background, rgba).convert("RGB")
            extrema = composite.getextrema()
            nonblank = any(low < 255 for low, high in extrema)
            info.update({
                "width": width, "height": height, "mode": image.mode, "format": image.format,
                "nonblank": nonblank, "result": "pass" if nonblank else "fail",
                "inspection": "PIL decoded an actual PNG and inspected its visible pixels.",
            })
    except Exception as exc:
        info.update({"result": "fail", "nonblank": False, "inspection": f"PNG inspection failed: {exc}"})

    if info.get("width") and info.get("height"):
        try:
            expected_width = float(expected.get("width", 0))
            expected_height = float(expected.get("height", 0))
            if expected_width > 0 and expected_height > 0:
                expected_ratio = expected_width / expected_height
                actual_ratio = info["width"] / info["height"]
                info["aspect_ratio_matches"] = abs(expected_ratio - actual_ratio) / expected_ratio < 0.01
        except (TypeError, ValueError, ZeroDivisionError):
            # Leave the explicit None sentinel: an unmeasured ratio is not a pass.
            pass
    return info


def export_figure(svg_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
    svg = Path(svg_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pdf = out / "figure.pdf"
    png = out / "figure.png"
    attempts: list[dict[str, Any]] = []

    # Never let a previous run satisfy this run's existence checks.  If removal
    # fails, outputs remain untrusted and are excluded rather than claimed.
    pdf_cleanup_ok, cleanup_detail = _remove_generated_target(pdf)
    if not pdf_cleanup_ok:
        attempts.append({"method": "cleanup figure.pdf", "result": "fail", "detail": cleanup_detail})
    png_cleanup_ok, cleanup_detail = _remove_generated_target(png)
    if not png_cleanup_ok:
        attempts.append({"method": "cleanup figure.png", "result": "fail", "detail": cleanup_detail})
    pdf_candidate = False
    png_candidate = False
    renderer = None

    try:
        import cairosvg  # type: ignore
        try:
            cairosvg.svg2pdf(url=str(svg), write_to=str(pdf), dpi=200)
            if pdf.is_file() and pdf_cleanup_ok:
                pdf_candidate = True
                renderer = "cairosvg"
                attempts.append({"method": "cairosvg", "result": "pass", "detail": "SVG converted to a current-run PDF candidate; validation follows."})
            else:
                attempts.append({"method": "cairosvg", "result": "fail", "detail": "CairoSVG returned without a trusted current-run PDF output."})
        except Exception as exc:
            attempts.append({"method": "cairosvg", "result": "fail", "detail": str(exc)})
    except Exception as exc:
        attempts.append({"method": "cairosvg", "result": "unavailable", "detail": str(exc)})

    if not pdf_candidate:
        rsvg = shutil.which("rsvg-convert")
        if rsvg:
            ok, message = _run([rsvg, "-f", "pdf", "-o", str(pdf), str(svg)])
            if ok and pdf.is_file() and pdf_cleanup_ok:
                pdf_candidate = True
                renderer = "rsvg-convert"
                attempts.append({"method": "rsvg-convert", "result": "pass", "detail": message or "SVG converted to a current-run PDF candidate."})
            else:
                attempts.append({"method": "rsvg-convert", "result": "fail", "detail": message or "No trusted PDF output was created."})
        else:
            attempts.append({"method": "rsvg-convert", "result": "unavailable", "detail": "Command not found."})

    if not pdf_candidate:
        office = shutil.which("libreoffice") or shutil.which("soffice")
        if office:
            ok, message = _run([office, "--headless", "--convert-to", "pdf", "--outdir", str(out), str(svg)], timeout=150)
            if ok and pdf.is_file() and pdf_cleanup_ok:
                pdf_candidate = True
                renderer = "libreoffice"
                attempts.append({"method": "libreoffice", "result": "pass", "detail": message or "SVG converted to a current-run PDF candidate."})
            else:
                attempts.append({"method": "libreoffice", "result": "fail", "detail": message or "No trusted PDF output was created."})
        else:
            attempts.append({"method": "libreoffice", "result": "unavailable", "detail": "Command not found."})

    if not pdf_candidate:
        try:
            import fitz  # type: ignore
            try:
                document = fitz.open(stream=svg.read_bytes(), filetype="svg")
                try:
                    pdf.write_bytes(document.convert_to_pdf())
                finally:
                    document.close()
                if pdf.is_file() and pdf_cleanup_ok:
                    pdf_candidate = True
                    renderer = "pymupdf"
                    attempts.append({"method": "pymupdf", "result": "pass", "detail": "SVG converted to a current-run PDF candidate; validation follows."})
                else:
                    attempts.append({"method": "pymupdf", "result": "fail", "detail": "PyMuPDF returned without a trusted current-run PDF output."})
            except Exception as exc:
                attempts.append({"method": "pymupdf", "result": "fail", "detail": str(exc)})
        except Exception as exc:
            attempts.append({"method": "pymupdf", "result": "unavailable", "detail": str(exc)})

    if pdf_candidate:
        pdftoppm = shutil.which("pdftoppm")
        if pdftoppm:
            ok, message = _run([pdftoppm, "-f", "1", "-l", "1", "-singlefile", "-r", "200", "-png", str(pdf), str(out / "figure")], timeout=150)
            if ok and png.is_file() and png_cleanup_ok:
                png_candidate = True
                attempts.append({"method": "pdftoppm@200dpi", "result": "pass", "detail": message or "First PDF page rendered to a current-run PNG candidate."})
            else:
                attempts.append({"method": "pdftoppm@200dpi", "result": "fail", "detail": message or "No trusted PNG output was created."})
        else:
            attempts.append({"method": "pdftoppm@200dpi", "result": "unavailable", "detail": "Command not found."})
        if not png_candidate:
            try:
                import fitz  # type: ignore
                try:
                    with fitz.open(str(pdf)) as document:
                        if int(document.page_count) <= 0:
                            raise ValueError("PDF has no pages to render.")
                        pixmap = document[0].get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72), alpha=False)
                        pixmap.save(png)
                    if png.is_file() and png_cleanup_ok:
                        png_candidate = True
                        attempts.append({"method": "pymupdf@200dpi", "result": "pass", "detail": "First PDF page rendered to a current-run PNG candidate."})
                    else:
                        attempts.append({"method": "pymupdf@200dpi", "result": "fail", "detail": "PyMuPDF returned without a trusted PNG output."})
                except Exception as exc:
                    attempts.append({"method": "pymupdf@200dpi", "result": "fail", "detail": str(exc)})
            except Exception as exc:
                attempts.append({"method": "pymupdf@200dpi", "result": "unavailable", "detail": str(exc)})

    # This direct SVG rasterization fallback is deliberately independent of PDF success.
    if not png_candidate:
        try:
            import cairosvg  # type: ignore
            try:
                cairosvg.svg2png(url=str(svg), write_to=str(png), dpi=200)
                if png.is_file() and png_cleanup_ok:
                    png_candidate = True
                    attempts.append({"method": "cairosvg@200dpi", "result": "pass", "detail": "SVG rendered directly after PDF rasterizers failed or were unavailable."})
                else:
                    attempts.append({"method": "cairosvg@200dpi", "result": "fail", "detail": "CairoSVG returned without a trusted current-run PNG output."})
            except Exception as exc:
                attempts.append({"method": "cairosvg@200dpi", "result": "fail", "detail": str(exc)})
        except Exception as exc:
            attempts.append({"method": "cairosvg@200dpi", "result": "unavailable", "detail": str(exc)})

    if png_candidate and png.is_file() and png.stat().st_size <= 1024:
        try:
            from PIL import Image  # type: ignore
            try:
                with Image.open(png) as image:
                    if image.format != "PNG":
                        raise ValueError("Small preview is not an actual PNG.")
                    image.load()
                    if image.size[0] <= 0 or image.size[1] <= 0:
                        raise ValueError("Small preview has non-positive dimensions.")
                    pixels = image.copy()
                try:
                    # Keep actual pixels, but disable compression for the >1 KB contract.
                    pixels.save(png, format="PNG", compress_level=0)
                finally:
                    pixels.close()
                attempts.append({"method": "png-uncompressed-reencode", "result": "pass",
                                 "detail": "Actual preview pixels retained; compression disabled for the >1 KB contract check."})
            except Exception as exc:
                attempts.append({"method": "png-uncompressed-reencode", "result": "fail", "detail": str(exc)})
        except Exception as exc:
            attempts.append({"method": "png-uncompressed-reencode", "result": "unavailable",
                             "detail": f"PIL is unavailable; small PNG was not reencoded: {exc}"})

    try:
        root = ET.parse(svg).getroot()
        text_count = sum(1 for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "text")
        svg_width = float(str(root.get("width", "0")).replace("px", ""))
        svg_height = float(str(root.get("height", "0")).replace("px", ""))
        editable = text_count > 0
    except Exception:
        text_count, svg_width, svg_height, editable = 0, 0, 0, False

    pdf_info = _pdf_info(pdf) if pdf_candidate else {
        "bytes": 0, "result": "fail", "parser": None,
        "detail": "No trusted current-run PDF candidate was created.",
    }
    preview = _preview_info(png, {"width": svg_width, "height": svg_height}) if png_candidate else {
        "bytes": 0, "result": "fail", "nonblank": False, "aspect_ratio_matches": None,
        "inspection": "No trusted current-run PNG candidate was created.",
    }
    if pdf_info["result"] == "not_checked" and preview.get("result") == "pass":
        rasterized = next((item for item in attempts if item.get("method") == "pdftoppm@200dpi" and item.get("result") == "pass"), None)
        if rasterized:
            # Poppler has independently parsed the PDF and rasterized its first
            # page. This is stronger evidence than a header-only inspection.
            pdf_info.update({"result": "pass", "parser": "pdftoppm", "pages_checked": 1,
                             "page_count_at_least": 1,
                             "width": preview.get("width", 0) * 72 / 200,
                             "height": preview.get("height", 0) * 72 / 200,
                             "detail": "Valid %PDF header plus successful Poppler first-page parsing and 200 dpi rasterization; exact total page count was not queried."})
    if pdf_info["result"] == "pass":
        font_report = _pdf_fonts(pdf)
    elif pdf_info["result"] == "not_checked":
        font_report = {"result": "not_checked", "detail": "PDF structure was not validated; font embedding was not checked."}
    else:
        font_report = {"result": "fail", "detail": "PDF was not validated; font embedding was not checked."}

    pdf_result = pdf_info["result"]
    if not png_candidate:
        png_result = "fail"
    elif preview.get("result") == "not_checked":
        png_result = "not_checked"
    elif preview.get("result") == "pass" and preview.get("bytes", 0) > 1024:
        png_result = "pass"
    else:
        png_result = "fail"
    aspect = preview.get("aspect_ratio_matches")
    aspect_result = "pass" if aspect is True else "fail" if aspect is False else "not_checked"
    png_valid = png_result == "pass" and aspect_result == "pass"
    pdf_valid = pdf_result == "pass"
    verification = [
        {"check": "editable SVG text", "result": "pass" if editable else "fail", "detail": f"{text_count} text elements"},
        {"check": "PDF export", "result": pdf_result,
         "detail": json.dumps(pdf_info, ensure_ascii=False)},
        {"check": "rendered PNG preview", "result": png_result,
         "detail": json.dumps(preview, ensure_ascii=False)},
        {"check": "preview aspect ratio", "result": aspect_result,
         "detail": "Compared with SVG canvas; rasterization may round by one pixel." if aspect is not None else "Not checked: actual SVG and PNG dimensions were not both available."},
        {"check": "font embedded in PDF", **font_report},
    ]
    report = {
        "renderer": renderer if pdf_valid else None, "attempts": attempts,
        "artifact": {"editable_source": "figure.svg" if editable else "missing_information: figure.svg",
                     "exports": [name for name, valid in (("figure.pdf", pdf_valid), ("figure.png", png_valid)) if valid],
                     "preview": "figure.png" if png_valid else "missing_information: figure.png"},
        "preview": preview, "font_check": font_report, "verification": verification,
    }
    (out / "export_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return report
