import pytest

from nexus_server.adapters.model_responses import completion_text, embedding_vectors
from nexus_server.problem import ApiProblem


@pytest.mark.parametrize("choices", [None, {}, [], [None], [{"message": "unexpected"}]])
def test_malformed_chat_messages_return_upstream_errors(choices):
    with pytest.raises(ApiProblem) as exc:
        completion_text({"choices": choices})
    assert exc.value.status == 502
    assert exc.value.code == "compute_backend_response"


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize(
    "rows", [[[]], [[1], [2, 3]], [[None]], [[True]], [[float("nan")]], [[1, "x"]]]
)
def test_malformed_embeddings_are_not_stored(native, rows):
    payload = (
        {"embeddings": rows}
        if native
        else {"data": [{"embedding": row} for row in rows]}
    )
    with pytest.raises(ApiProblem) as exc:
        embedding_vectors(payload, len(rows), native_ollama=native)
    assert exc.value.status == 502
    assert exc.value.code == "compute_backend_response"
