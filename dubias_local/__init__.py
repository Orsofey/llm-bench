"""Offline subset of Dubias. No cache or remote sources."""
import os, json
from pathlib import Path
from typing import Any
import numpy as np
from ._analysis import Scorer
from ._challenge import generate_challenges
from ._codec import decode_detector
from ._types import LmfpdError

_DETECTOR_SCHEMA = "shared-detector-v2"
_DETECTOR = "shared_detector.bin"
Data = tuple[str, Scorer]

def _supports(bank: Any, detector: Any) -> bool:
    models = bank.get("models") if isinstance(bank, dict) else None
    if not isinstance(models, list) or not isinstance(detector, dict):
        return False
    ids, counts = detector.get("model_ids"), detector.get("response_counts")
    if (detector.get("schema") != _DETECTOR_SCHEMA or bank.get("built_at") != detector.get("bank_built_at")
            or not isinstance(ids, list) or not isinstance(counts, (list, np.ndarray))
            or len(models) != len(ids) or len(counts) < len(ids)):
        return False
    for model, model_id, count in zip(models, ids, counts):
        response_count = model.get("response_count") if isinstance(model, dict) else None
        if (not isinstance(model, dict) or model.get("id") != model_id or isinstance(response_count, bool)
                or response_count != count):
            return False
    return True


def _reference_data(bank: Any, detector: Any) -> Data:
    """Scoring reads only `built_at` and the model names and counts from the bank. `bundle.json` repeats them at its
    top level, so it can stand in for `unified_bank.json`."""
    if not _supports(bank, detector):
        raise LmfpdError("The reference bank does not match its detector.")
    return bank["built_at"], Scorer(bank, detector)


def _read_dir(directory: str) -> Data:
    """Reads `unified_bank.json` and `shared_detector.bin` from a directory such as `projects/data`."""
    parsed = []
    for name, parse in (("unified_bank.json", json.loads), (_DETECTOR, decode_detector)):
        path = os.path.join(directory, name)
        try:
            parsed.append(parse(Path(path).read_bytes()))
        except Exception:
            raise LmfpdError(f"Cannot read {path}.") from None
    return _reference_data(*parsed)
