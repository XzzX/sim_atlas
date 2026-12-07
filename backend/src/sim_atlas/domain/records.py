"""Records the storage keeps: the stored node and execution result."""

import base64
import gzip
from typing import Annotated

import numpy as np
from pydantic import BeforeValidator, ConfigDict, PlainSerializer
from sim_atlas_models import ExecutionResultResponse, NodeResponse


def nd_array_custom_before_validator(x: np.ndarray | dict[str, str]) -> np.ndarray:
    if isinstance(x, np.ndarray):
        return x
    raw = gzip.decompress(base64.b64decode(x["data"]))
    return np.frombuffer(raw, dtype=np.dtype(x["dtype"]))


def nd_array_custom_serializer(x: np.ndarray) -> dict[str, str]:
    data = {
        "dtype": str(x.dtype),
        "data": base64.b64encode(gzip.compress(x.tobytes())).decode("utf-8"),
    }

    return data


NdArray = Annotated[
    np.ndarray,
    BeforeValidator(nd_array_custom_before_validator),
    PlainSerializer(nd_array_custom_serializer, return_type=dict[str, str]),
]


class NodeMetadata(NodeResponse):
    embedding: NdArray | None = None

    model_config = ConfigDict(arbitrary_types_allowed=True)


class ExecutionResultMetadata(ExecutionResultResponse):
    hash: str = ""
