""".anchorproj save/load tests."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from anchorplan.persistence import ProjectFileError, load_project, save_project
from anchorplan.schema import SCHEMA_VERSION, SelectedAnchor, SiteModel


def test_round_trip_minimal(tmp_path: Path, minimal_site: SiteModel, png_bytes: bytes):
    out = save_project(minimal_site, png_bytes, "png", tmp_path / "min")
    assert out.suffix == ".anchorproj"
    assert out.exists()

    site2, bp, ext, artifacts = load_project(out)
    assert ext == "png"
    assert bp == png_bytes
    assert artifacts == {}
    # The save_project rewrites image_filename to the canonical name.
    expected = minimal_site.model_copy(
        update={
            "blueprint": minimal_site.blueprint.model_copy(
                update={"image_filename": "blueprint.png"}
            )
        }
    )
    assert site2.model_dump() == expected.model_dump()


def test_round_trip_full(tmp_path: Path, full_site: SiteModel, png_bytes: bytes):
    out = save_project(full_site, png_bytes, "PNG", tmp_path / "full")
    site2, _, _, _ = load_project(out)
    expected = full_site.model_copy(
        update={
            "blueprint": full_site.blueprint.model_copy(
                update={"image_filename": "blueprint.png"}
            )
        }
    )
    assert site2.model_dump() == expected.model_dump()


def test_pdf_blueprint(tmp_path: Path, minimal_site: SiteModel):
    pdf = b"%PDF-1.7\nfake pdf body\n%%EOF"
    out = save_project(minimal_site, pdf, "pdf", tmp_path / "pdfproj")
    site2, bp, ext, _ = load_project(out)
    assert ext == "pdf"
    assert bp == pdf
    assert site2.blueprint.image_filename == "blueprint.pdf"


def test_artifacts_round_trip(tmp_path: Path, minimal_site: SiteModel, png_bytes: bytes):
    art = {"mc_results_baseline.npy": b"\x93NUMPYfakearray", "diagnostics.txt": b"ok"}
    out = save_project(minimal_site, png_bytes, "png", tmp_path / "art", artifacts=art)
    _, _, _, artifacts = load_project(out)
    assert artifacts == art


def test_scenario_artifact_must_be_provided(tmp_path: Path, full_site: SiteModel, png_bytes: bytes):
    # Reference an artifact that isn't provided
    s = full_site.scenarios[0]
    s2 = s.model_copy(update={"monte_carlo_results_filename": "mc_baseline.npy"})
    bad_site = full_site.model_copy(update={"scenarios": [s2]})
    with pytest.raises(ProjectFileError):
        save_project(bad_site, png_bytes, "png", tmp_path / "ref")

    # Providing it satisfies the check
    out = save_project(
        bad_site,
        png_bytes,
        "png",
        tmp_path / "ref",
        artifacts={"mc_baseline.npy": b"data"},
    )
    site2, _, _, artifacts = load_project(out)
    assert site2.scenarios[0].monte_carlo_results_filename == "mc_baseline.npy"
    assert artifacts["mc_baseline.npy"] == b"data"


def test_unsupported_blueprint_extension(tmp_path: Path, minimal_site: SiteModel):
    with pytest.raises(ProjectFileError):
        save_project(minimal_site, b"x", "bmp", tmp_path / "bad")


def test_load_rejects_unknown_schema_version(tmp_path: Path, minimal_site: SiteModel, png_bytes: bytes):
    out = tmp_path / "bad.anchorproj"
    payload = minimal_site.model_copy(
        update={
            "blueprint": minimal_site.blueprint.model_copy(
                update={"image_filename": "blueprint.png"}
            )
        }
    ).model_dump()
    payload["schema_version"] = SCHEMA_VERSION + 7
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("project.json", json.dumps(payload))
        z.writestr("blueprint.png", png_bytes)
    with pytest.raises(ProjectFileError):
        load_project(out)


def test_load_rejects_missing_blueprint(tmp_path: Path, minimal_site: SiteModel):
    out = tmp_path / "miss.anchorproj"
    expected = minimal_site.model_copy(
        update={
            "blueprint": minimal_site.blueprint.model_copy(
                update={"image_filename": "blueprint.png"}
            )
        }
    )
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("project.json", json.dumps(expected.model_dump()))
    with pytest.raises(ProjectFileError):
        load_project(out)


def test_load_rejects_bad_zip(tmp_path: Path):
    f = tmp_path / "garbage.anchorproj"
    f.write_bytes(b"this is not a zip file")
    with pytest.raises(ProjectFileError):
        load_project(f)


def test_load_rejects_invalid_json(tmp_path: Path, png_bytes: bytes):
    out = tmp_path / "badjson.anchorproj"
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("project.json", "{ not valid json")
        z.writestr("blueprint.png", png_bytes)
    with pytest.raises(ProjectFileError):
        load_project(out)


def test_load_rejects_validation_failure(tmp_path: Path, minimal_site: SiteModel, png_bytes: bytes):
    out = tmp_path / "valfail.anchorproj"
    payload = minimal_site.model_dump()
    payload["blueprint"]["image_filename"] = "blueprint.png"
    payload["units"] = "lightyears"  # not in Literal
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("project.json", json.dumps(payload))
        z.writestr("blueprint.png", png_bytes)
    with pytest.raises(ProjectFileError):
        load_project(out)


def test_load_rejects_missing_file(tmp_path: Path):
    with pytest.raises(ProjectFileError):
        load_project(tmp_path / "does_not_exist.anchorproj")


def test_save_canonicalizes_blueprint_filename(tmp_path: Path, minimal_site: SiteModel, png_bytes: bytes):
    # Even if site.blueprint.image_filename was "something_else.png", the
    # saved file is named blueprint.png and the model in the zip reflects that.
    site = minimal_site.model_copy(
        update={
            "blueprint": minimal_site.blueprint.model_copy(
                update={"image_filename": "wrong-name.png"}
            )
        }
    )
    out = save_project(site, png_bytes, "png", tmp_path / "canon")
    site2, _, _, _ = load_project(out)
    assert site2.blueprint.image_filename == "blueprint.png"


def test_selectedanchor_round_trip(tmp_path: Path, full_site: SiteModel, png_bytes: bytes):
    # Spot-check that nested types survive round trip
    out = save_project(full_site, png_bytes, "png", tmp_path / "sel")
    site2, _, _, _ = load_project(out)
    anchors = site2.scenarios[0].selected_anchors
    assert all(isinstance(a, SelectedAnchor) for a in anchors)
    assert anchors[0].mount_type == "wall"
    assert anchors[1].mount_type == "column"
