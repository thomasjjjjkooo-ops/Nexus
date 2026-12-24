"""Common validation for OpenAI-compatible model responses."""

from math import isfinite

from nexus_server.problem import ApiProblem


def optional_object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def completion_text(
    payload: object, *, error_code: str = "compute_backend_response"
) -> str:
    choices = optional_object(payload).get("choices")
    if isinstance(choices, list) and choices:
        message = optional_object(choices[0]).get("message")
        text = optional_object(message).get("content")
        if isinstance(text, str):
            return text
    raise ApiProblem(502, error_code, "The model returned no usable completion text.")


def embedding_vectors(
    payload: object, count: int, *, native_ollama: bool = False
) -> list[list[int | float]]:
    data = optional_object(payload).get("embeddings" if native_ollama else "data")
    vectors: list[list[int | float]] = []
    if isinstance(data, list) and len(data) == count:
        for item in data:
            row = item if native_ollama else optional_object(item).get("embedding")
            if (
                not isinstance(row, list)
                or not row
                or (vectors and len(row) != len(vectors[0]))
                or not all(
                    type(n) is int or (isinstance(n, float) and isfinite(n))
                    for n in row
                )
            ):
                break
            vectors.append(row)
        else:
            return vectors
    raise ApiProblem(
        502, "compute_backend_response", "The model returned no usable embeddings."
    )
