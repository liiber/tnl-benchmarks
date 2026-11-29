from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from src.api.main import app
from tests.integration.support import GP7, ingest_log

BLAS_ROW = {
    "operation": "copy",
    "precision": "double",
    "device": "host",
    "performer": "TNL",
    "loops": "10",
}


def _blas(time: str) -> dict[str, str]:
    return {**BLAS_ROW, "time": time}


@pytest.fixture
async def client(database: None) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http_client:
        yield http_client


async def test_results_are_served_with_their_values(
    client: AsyncClient, tmp_path: Path
) -> None:
    await ingest_log(
        tmp_path,
        [{**_blas("1.0e-03"), "iterations": "7"}],
        benchmark_name="tnl-benchmark-blas",
    )

    response = await client.post(
        "/api/v1/results", json={"benchmarks": ["tnl-benchmark-blas"]}
    )

    assert response.status_code == 200
    page = response.json()
    assert page["total"] == 1
    (item,) = page["items"]
    assert item["operation"] == "copy"
    assert item["time"] == 1.0e-03
    assert item["machine"] == "gp7.fjfi.cvut.cz"
    assert item["extraValues"] == {"iterations": "7"}
    assert item["metadata"]["precision"] == "double"


async def test_compare_flags_a_slowdown_above_the_threshold(
    client: AsyncClient, tmp_path: Path
) -> None:
    await ingest_log(
        tmp_path / "1", [_blas("1.00e-03")], benchmark_name="tnl-benchmark-blas"
    )
    await ingest_log(
        tmp_path / "2", [_blas("1.20e-03")], benchmark_name="tnl-benchmark-blas"
    )

    response = await client.post(
        "/api/v1/regressions/compare", json={"baselineRunId": 1, "targetRunId": 2}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["hasRegressions"] is True
    (item,) = body["items"]
    assert item["timeChangePct"] == pytest.approx(20.0)


async def test_compare_rejects_runs_from_different_machines(
    client: AsyncClient, tmp_path: Path
) -> None:
    await ingest_log(
        tmp_path / "gp7", [_blas("1.0e-03")], benchmark_name="tnl-benchmark-blas"
    )
    await ingest_log(
        tmp_path / "gp8",
        [_blas("1.1e-03")],
        metadata={**GP7, "host name": "gp8.fjfi.cvut.cz"},
        benchmark_name="tnl-benchmark-blas",
    )

    response = await client.post(
        "/api/v1/regressions/compare", json={"baselineRunId": 1, "targetRunId": 2}
    )

    assert response.status_code == 400
    assert "different machines" in response.json()["detail"]


async def test_baseline_is_used_when_no_run_is_given(
    client: AsyncClient, tmp_path: Path
) -> None:
    await ingest_log(
        tmp_path / "1", [_blas("1.00e-03")], benchmark_name="tnl-benchmark-blas"
    )
    await ingest_log(
        tmp_path / "2", [_blas("1.01e-03")], benchmark_name="tnl-benchmark-blas"
    )

    set_response = await client.post(
        "/api/v1/regressions/baselines/tnl-benchmark-blas", json={"baselineRunId": 1}
    )
    compare_response = await client.post(
        "/api/v1/regressions/compare", json={"benchmarks": ["tnl-benchmark-blas"]}
    )

    assert set_response.status_code == 200
    assert set_response.json()["baselineRunId"] == 1
    assert compare_response.status_code == 200
    (summary,) = compare_response.json()["summaries"]
    assert (summary["baselineRunId"], summary["targetRunId"]) == (1, 2)
    assert summary["regressions"] == 0
