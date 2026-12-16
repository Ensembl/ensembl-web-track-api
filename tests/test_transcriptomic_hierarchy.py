"""Handover preparation and recursive grouping."""

import uuid
from copy import deepcopy

import pytest

from tracks.transcriptomic import build_selection_hierarchy, prepare_configuration


def selection(identifier, levels, metadata, **provenance):
    return {
        "selection_id": identifier,
        "selection_hierarchy": levels,
        "metadata": {key: {"value": value} for key, value in metadata.items()},
        "provenance": provenance,
    }


def test_hierarchy_keeps_order_and_case_and_supports_direct_and_child_tracks():
    records = [
        selection("aggregate", ["study"], {"study": "Project"}),
        selection(
            "run",
            ["study", "biosample", "run"],
            {"study": "Project"},
            biosample_accession="sample",
            run_accessions=["RUN1"],
        ),
        selection("other", ["study"], {"study": "project"}),
    ]
    original = deepcopy(records)
    tree = build_selection_hierarchy(records)
    assert [(node["value"], node["selection_ids"]) for node in tree] == [
        ("Project", ["aggregate"]),
        ("project", ["other"]),
    ]
    sample = tree[0]["children"][0]
    assert (sample["level"], sample["display_label"]) == ("biosample", "sample")
    assert sample["children"][0] == {
        "level": "run",
        "value": "RUN1",
        "display_label": "RUN1",
        "selection_ids": ["run"],
        "children": [],
    }
    assert records == original


def test_missing_metadata_keeps_a_null_group():
    assert build_selection_hierarchy([selection("missing", ["tissue"], {})]) == [
        {
            "level": "tissue",
            "value": None,
            "display_label": None,
            "selection_ids": ["missing"],
            "children": [],
        }
    ]
    assert build_selection_hierarchy([]) == []


@pytest.mark.parametrize("levels", [[], [None], ["biosample"], ["run"]])
def test_invalid_hierarchy_or_missing_relationship_is_rejected(levels):
    with pytest.raises(ValueError):
        build_selection_hierarchy([selection("run", levels, {})])
    with pytest.raises(ValueError, match="Duplicate selection_id"):
        build_selection_hierarchy([selection("run", ["study"], {})] * 2)


@pytest.fixture
def records():
    genome_id = str(uuid.uuid4())
    products = [
        ("Coverage forward", "bigwig", "coverage_forward", "summary", "bw"),
        ("Coverage reverse", "bigwig", "coverage_reverse", "summary", "bw"),
        ("Splice junction", "bigbed", "splice_junction", "details", "bb"),
        ("Gene model", "bigbed", "models", "details", "bb"),
    ]
    result = []
    for track_type, file_format, directory, role, extension in products:
        name = f"run-{directory}"
        path = f"/input/GCA_000003025.6/RUN1/{directory}/RUN1.{extension}"
        result.append(
            {
                "assembly_uuid": genome_id,
                "description": f"{directory} for RUN1.",
                "track_source": {
                    "name": "Test archive",
                    "url": "https://example.org/RUN1",
                    "details": "Run RUN1",
                },
                "dataset_source": {"name": path, "type": file_format},
                "track_files": {role: path},
                "track_metadata_payload": {
                    "selection_id": name,
                    "selection_hierarchy": ["Tissue", "Biosample", "Run"],
                    "metadata": {
                        "Track type": {"value": track_type, "filter_type": "core"},
                        "Tissue": {"value": "Liver", "filter_type": "core"},
                        "Biosample": {"value": "SAMPLE1", "filter_type": "extra"},
                        "Run": {"value": "RUN1", "filter_type": "extra"},
                    },
                    "provenance": {"run_accessions": ["RUN1"]},
                    "display_label": "RUN1",
                    "selection_level": "run",
                    "data_type": "rnaseq",
                    "target_genome": {
                        "species": "Sus scrofa",
                        "assembly": "GCA_000003025.6",
                        "assembly_uuid": genome_id,
                    },
                },
            }
        )
    return result


def test_preparation_groups_filter_counts_and_flattens_metadata(records):
    original = deepcopy(records)
    prepared = prepare_configuration(records)
    assert prepared["track_count"] == 4
    assert prepared["filters"] == {
        "core": {
            "Tissue": [{"value": "Liver", "count": 4}],
            "Track type": [
                {"value": "Coverage forward", "count": 1},
                {"value": "Coverage reverse", "count": 1},
                {"value": "Gene model", "count": 1},
                {"value": "Splice junction", "count": 1},
            ],
        },
        "extra": {
            "Biosample": [{"value": "SAMPLE1", "count": 4}],
            "Run": [{"value": "RUN1", "count": 4}],
        },
    }
    for selection, record in zip(prepared["selections"], records, strict=True):
        assert selection["metadata"] == {
            key: entry["value"]
            for key, entry in record["track_metadata_payload"]["metadata"].items()
        }
    assert {s["track_products"][0]["track_type"] for s in prepared["selections"]} == {
        "bigwig",
        "bigbed",
    }
    assert [s["track_products"][0]["description"] for s in prepared["selections"]] == [
        record["description"] for record in records
    ]
    assert prepared["selection_hierarchy"] == build_selection_hierarchy(
        [r["track_metadata_payload"] for r in records]
    )
    assert records == original


def test_missing_filter_type_is_rejected(records):
    del records[0]["track_metadata_payload"]["metadata"]["Tissue"]["filter_type"]
    with pytest.raises(ValueError, match="metadata field 'Tissue'.*filter_type"):
        prepare_configuration(records)


def test_preparation_keeps_distinct_run_accessions_for_aggregates(records):
    run, aggregate, single_run, unknown_runs = [
        record["track_metadata_payload"] for record in records
    ]
    run["metadata"]["Track level"] = {"value": "Run", "filter_type": "core"}
    for selection in (aggregate, single_run, unknown_runs):
        selection["selection_level"] = "tissue"
        selection["selection_hierarchy"] = ["Tissue"]
        selection["metadata"]["Track level"] = {
            "value": "Aggregate",
            "filter_type": "core",
        }
    aggregate["provenance"]["run_accessions"] = ["RUN2", "RUN1", " RUN2 "]
    unknown_runs["provenance"] = {}

    preparations = prepare_configuration(records)["selections"]

    assert [selection.get("run_count") for selection in preparations] == [
        None,
        2,
        1,
        None,
    ]
    assert [selection.get("run_accessions") for selection in preparations] == [
        None,
        ["RUN2", "RUN1"],
        ["RUN1"],
        None,
    ]
    assert all("provenance" not in selection for selection in preparations)


def test_description_is_optional_but_must_be_text(records):
    del records[0]["description"]
    assert (
        prepare_configuration(records)["selections"][0]["track_products"][0][
            "description"
        ]
        == ""
    )
    records[0]["description"] = {"invalid": "description"}
    with pytest.raises(TypeError, match="description must be a string"):
        prepare_configuration(records)
