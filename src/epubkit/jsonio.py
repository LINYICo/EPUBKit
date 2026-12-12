import json
import math
from typing import Any


def checked[T](value: T) -> T:
    if isinstance(value, str):
        value.encode("utf-8")
    return value


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[checked(key)] = checked(value)
    return result


def checked_array(items: list[Any]) -> list[Any]:
    for item in items:
        checked(item)
    return items


def finite_number(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Nonfinite JSON number")
    return result


def load_json(data: bytes | str) -> Any:
    try:
        return checked(
            json.loads(
                data,
                object_pairs_hook=unique_object,
                array_hook=checked_array,
                parse_constant=finite_number,
                parse_float=finite_number,
            )
        )
    except RecursionError as exc:
        raise ValueError("JSON nesting exceeds parser limit") from exc
    except UnicodeError as exc:
        raise ValueError("Invalid Unicode in JSON") from exc
