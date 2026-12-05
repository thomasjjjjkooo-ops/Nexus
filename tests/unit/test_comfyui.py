import json

import pytest

from nexus_server.adapters.comfyui import (
    apply_workflow_parameters,
    history_images,
    image_type,
    progress_event,
    validate_parameter_schema,
)
from nexus_server.problem import ApiProblem


def test_progress_only_accepts_events_from_this_prompt():
    def event(identity, value):
        return json.dumps(
            {
                "type": "progress",
                "data": {"prompt_id": identity, "node": "8", "value": value, "max": 4},
            }
        )

    assert progress_event(event("other", 2), "target") is None
    assert progress_event(event("target", 2), "target") == {
        "event": "progress",
        "node": "8",
        "progress_value": 2,
        "progress_max": 4,
    }
    assert "progress_value" not in progress_event(event("target", 5), "target")
    assert progress_event(b"binary preview", "target") is None


def test_results_only_index_safe_upstream_image_paths():
    image = {"filename": "preview.png", "subfolder": "nexus/outputs", "type": "output"}
    history = {
        "outputs": {
            "8": {
                "images": [
                    image,
                    image,
                    {**image, "subfolder": "../private"},
                    {**image, "filename": "/elsewhere.png"},
                    {**image, "type": "input"},
                ]
            }
        }
    }
    assert history_images(history) == [image]
    assert image_type(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert image_type(b"<html>not an image</html>") is None


def test_parameter_schema_validation_and_injection():
    graph = {
        "1": {
            "class_type": "EmptyImage",
            "inputs": {
                "width": 512,
                "height": 512,
                "cfg": 7.5,
                "enable": True,
                "sampler": "euler",
            },
        },
        "2": {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": "Nexus", "images": ["1", 0]},
        },
    }
    schema = [
        {
            "key": "width",
            "label": "Width",
            "node_id": "1",
            "input_key": "width",
            "kind": "int",
            "min_value": 64,
            "max_value": 2048,
        },
        {
            "key": "cfg",
            "label": "CFG",
            "node_id": "1",
            "input_key": "cfg",
            "kind": "float",
            "min_value": 1.0,
            "max_value": 20.0,
        },
        {
            "key": "enable",
            "label": "Enable",
            "node_id": "1",
            "input_key": "enable",
            "kind": "bool",
        },
        {
            "key": "sampler",
            "label": "Sampler",
            "node_id": "1",
            "input_key": "sampler",
            "kind": "select",
            "options": ["euler", "dpmpp_2m"],
        },
        {
            "key": "prefix",
            "label": "Prefix",
            "node_id": "2",
            "input_key": "filename_prefix",
            "kind": "text",
        },
    ]
    validate_parameter_schema(graph, schema)

    patched, resolved = apply_workflow_parameters(
        graph,
        schema,
        {
            "width": 1024,
            "cfg": 6,
            "enable": False,
            "sampler": "dpmpp_2m",
            "prefix": "Studio",
        },
    )
    assert patched["1"]["inputs"]["width"] == 1024
    assert patched["1"]["inputs"]["cfg"] == 6.0
    assert patched["1"]["inputs"]["enable"] is False
    assert patched["1"]["inputs"]["sampler"] == "dpmpp_2m"
    assert patched["2"]["inputs"]["filename_prefix"] == "Studio"
    assert resolved == {
        "width": 1024,
        "cfg": 6.0,
        "enable": False,
        "sampler": "dpmpp_2m",
        "prefix": "Studio",
    }
    # Original graph must remain untouched
    assert graph["1"]["inputs"]["width"] == 512

    # Link binding must fail schema validation
    with pytest.raises(ValueError, match="node link"):
        validate_parameter_schema(
            graph,
            [
                {
                    "key": "bad_link",
                    "label": "Images",
                    "node_id": "2",
                    "input_key": "images",
                    "kind": "text",
                }
            ],
        )

    # Unknown parameter rejected
    with pytest.raises(ApiProblem) as exc:
        apply_workflow_parameters(graph, schema, {"unknown_key": "x"})
    assert exc.value.code == "comfy_invalid_parameter"

    # Range and select violations rejected
    with pytest.raises(ApiProblem) as exc_range:
        apply_workflow_parameters(graph, schema, {"width": 9999})
    assert exc_range.value.code == "comfy_invalid_parameter"

    with pytest.raises(ApiProblem) as exc_sel:
        apply_workflow_parameters(graph, schema, {"sampler": "invalid"})
    assert exc_sel.value.code == "comfy_invalid_parameter"
