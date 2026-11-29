import pytest

from src.ingest.converters import (
    convert_int_to_optional_bool,
    convert_to_optional_float,
    convert_to_optional_int,
    normalize_nullable,
)


class TestNormalizeNullable:
    @pytest.mark.parametrize("value", [None, "", "N/A", "NaN", "null"])
    def test_nullish_values_become_none(self, value: str | None) -> None:
        assert normalize_nullable(value) is None

    def test_valid_string_is_stripped(self) -> None:
        assert normalize_nullable("  Intel Core i7  ") == "Intel Core i7"

    def test_zero_is_a_value_not_null(self) -> None:
        assert normalize_nullable("0") == "0"


class TestToOptionalFloat:
    def test_scientific_notation(self) -> None:
        assert convert_to_optional_float("4.022910e-05") == pytest.approx(4.02291e-05)

    def test_nullish_value_is_none(self) -> None:
        assert convert_to_optional_float("N/A") is None


class TestToOptionalInt:
    def test_integer_string(self) -> None:
        assert convert_to_optional_int("10") == 10

    def test_integral_float_string(self) -> None:
        assert convert_to_optional_int("100000.0") == 100000


class TestToOptionalBoolFromInt:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("1", True),
            ("0", False),
            # TNL's CUDA metadata reports e.g. "GPU memory ECC enabled": "false"
            ("true", True),
            ("False", False),
            ("YES", True),
            ("no", False),
        ],
    )
    def test_known_spellings(self, value: str, expected: bool) -> None:
        assert convert_int_to_optional_bool(value) is expected

    def test_nullish_value_is_none(self) -> None:
        assert convert_int_to_optional_bool("N/A") is None

    def test_unparseable_raises(self) -> None:
        with pytest.raises(ValueError):
            convert_int_to_optional_bool("maybe")


class TestNonFiniteAndLossyValues:
    @pytest.mark.parametrize("value", ["nan", "-nan", "NaN", "inf", "-inf"])
    def test_non_finite_float_is_none(self, value: str) -> None:
        assert convert_to_optional_float(value) is None

    def test_large_int_keeps_every_digit(self) -> None:
        assert convert_to_optional_int("9007199254740993") == 9007199254740993

    def test_scientific_integral_int(self) -> None:
        assert convert_to_optional_int("1.048576e+06") == 1048576

    def test_fractional_int_raises_instead_of_truncating(self) -> None:
        with pytest.raises(ValueError):
            convert_to_optional_int("2.9")

    def test_non_finite_int_is_none(self) -> None:
        assert convert_to_optional_int("-nan") is None
