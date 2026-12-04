import json

from nexus_server.adapters.comfyui import history_images, image_type, progress_event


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
