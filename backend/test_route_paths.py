"""
FastAPI picks the first path that matches. A fixed path such as /routes/explore-pois declared AFTER /routes/{route_id}
is never reached: {route_id} swallows it and answers 422 'route_id must be an integer'.
"""

import pytest

from app.routers import routes as routes_router


def _get_paths():
    return [r.path for r in routes_router.router.routes if "GET" in (getattr(r, "methods", None) or ())]


def test_fixed_one_segment_paths_are_declared_before_the_route_id_path():
    paths = _get_paths()
    after = paths[paths.index("/{route_id}") + 1:]
    shadowed = [p for p in after if p.count("/") == 1 and "{" not in p]
    assert shadowed == [], f"unreachable because /{{route_id}} comes first: {shadowed}"


test_fixed_one_segment_paths_are_declared_before_the_route_id_path = pytest.mark.xfail(
    strict=True,
    reason="KNOWN BUG: GET /routes/explore-pois is declared after /{route_id} and answers 422. "
           "Move that function above get_route(); then this test passes and the xfail mark must be removed.",
)(test_fixed_one_segment_paths_are_declared_before_the_route_id_path)
