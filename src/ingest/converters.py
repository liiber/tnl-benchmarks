import math

type Scalar = str | int | float | bool | None


_NULLISH_VALUES = frozenset({"", "n/a", "na", "nan", "null"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "t", "y", "enabled"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off", "f", "n", "disabled"})


def normalize_nullable(value: Scalar) -> Scalar:
    if isinstance(value, str):
        normalized_value = value.strip()
        return (
            None if normalized_value.casefold() in _NULLISH_VALUES else normalized_value
        )

    return value


def convert_to_optional_str(value: Scalar) -> str | None:
    normalized_value = normalize_nullable(value)
    if normalized_value is None:
        return None

    return str(normalized_value)


def convert_to_optional_float(value: Scalar) -> float | None:
    normalized_value = normalize_nullable(value)
    if normalized_value is None:
        return None

    float_value = float(normalized_value)
    # TNL prints undefined results as "nan", "-nan" or "inf"; none of them is a measurement.
    if not math.isfinite(float_value):
        return None

    return float_value


def convert_to_optional_int(value: Scalar) -> int | None:
    normalized_value = normalize_nullable(value)
    if normalized_value is None:
        return None

    if isinstance(normalized_value, int):
        return normalized_value

    text_value = str(normalized_value)
    try:
        return int(text_value)
    except ValueError:
        pass

    float_value = convert_to_optional_float(text_value)
    if float_value is None:
        return None
    if not float_value.is_integer():
        raise ValueError(f"Expected an integer, got {text_value!r}")

    return int(float_value)


def convert_int_to_optional_bool(value: Scalar) -> bool | None:
    normalized_value = normalize_nullable(value)
    if normalized_value is None:
        return None

    text_value = str(normalized_value).casefold()
    if text_value in _TRUE_VALUES:
        return True

    if text_value in _FALSE_VALUES:
        return False

    int_value = convert_to_optional_int(text_value)
    if int_value is None:
        return None

    return bool(int_value)
