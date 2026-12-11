import json
import math
from typing import Any


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def finite_number(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Nonfinite JSON number")
    return result


def load_json(data: bytes) -> Any:
    try:
        result = json.loads(
            data,
            object_pairs_hook=unique_object,
            parse_constant=finite_number,
            parse_float=finite_number,
        )
        pending = [iter((result,))]
        while pending:
            for item in pending[-1]:
                if isinstance(item, str):
                    item.encode("utf-8")
                elif isinstance(item, dict):
                    for key in item:
                        key.encode("utf-8")
                    pending.append(iter(item.values()))
                    break
                elif isinstance(item, list):
                    pending.append(iter(item))
                    break
            else:
                pending.pop()
        return result
    except RecursionError as exc:
        raise ValueError("JSON nesting exceeds parser limit") from exc
    except UnicodeError as exc:
        raise ValueError("Invalid Unicode in JSON") from exc
