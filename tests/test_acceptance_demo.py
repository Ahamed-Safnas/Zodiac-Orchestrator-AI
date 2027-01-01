import asyncio

from scripts.acceptance_demo import run_demo


def test_all_eight_acceptance_scenarios():
    results = asyncio.run(run_demo())
    assert len(results) == 8
    assert all(result["passed"] for result in results)
