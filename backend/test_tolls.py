"""
Toll and vignette calculation: parsing of vignette names, the cheapest-vignette search, what the price import does when
prices change, which tunnels a route passes, Serbian motorway prices from a price list, and that every country module
has the same interface. Real country borders are used; prices are made up so the expected numbers are exact.
"""

import json

import pytest

from app.models.toll import TollItem, TollPriceList
from app.services import tolls, tolls_rs


# ---------- reading vignette names ----------

@pytest.mark.parametrize("name, days", [
    ("10-day vignette", 10),
    ("Vignette 7-day passenger car", 7),
    ("Annual vignette", 365),
    ("1-year vignette", 365),
    ("365-day vignette", 365),
    ("2-month vignette", 60),
    ("1-month vignette", 30),
    ("Weekend vignette (3 days)", None),
    ("County vignette 10-day", None),
    ("Regional vignette", None),
    ("Motorcycle 10-day vignette", None),
    ("Truck 1-day", None),
    ("Something else", None),
    ("", None),
])
def test_vignette_days(name, days):
    assert tolls.vignette_days(name) == days


def test_official_link_and_verified_date_are_read_from_the_info_text():
    info = "Buy online | Official: evinjeta.hu/en/buy | verified 2026-10-01"
    assert tolls.official_url(info) == "https://evinjeta.hu/en/buy"
    assert tolls.verified_on(info) == "2026-10-01"
    assert tolls.official_url("no link here") is None and tolls.verified_on(None) is None


# ---------- the cheapest set of vignettes ----------

TEN, THIRTY, YEAR = ({"name": "10-day", "days": 10, "price_eur": 10.0}, {"name": "30-day", "days": 30, "price_eur": 25.0},
                     {"name": "year", "days": 365, "price_eur": 80.0})


def names(chosen):
    return [c["name"] for c in chosen]


def test_one_short_trip_needs_the_shortest_vignette_that_fits():
    assert names(tolls.cover_days([1, 2, 3], [TEN, THIRTY, YEAR])) == ["10-day"]


def test_two_far_apart_stays_two_short_vignettes_when_cheaper_than_one_long():
    # way out on day 1, way back on day 25: 2 x 10 = 20 beats one 30-day at 25
    chosen = tolls.cover_days([1, 25], [TEN, THIRTY, YEAR])
    assert names(chosen) == ["10-day", "10-day"] and sum(c["price_eur"] for c in chosen) == 20.0
    assert [(c["first_day"], c["last_day"]) for c in chosen] == [(1, 1), (25, 25)]


def test_one_long_vignette_when_two_short_ones_cost_more():
    pricey = {"name": "10-day", "days": 10, "price_eur": 15.0}
    assert names(tolls.cover_days([1, 25], [pricey, THIRTY])) == ["30-day"]


def test_days_inside_one_vignette_are_covered_once():
    chosen = tolls.cover_days([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], [TEN, YEAR])
    assert names(chosen) == ["10-day"] and chosen[0]["first_day"] == 1 and chosen[0]["last_day"] == 10


def test_eleven_days_need_more_than_one_10_day_vignette():
    cheap_month = {"name": "30-day", "days": 30, "price_eur": 15.0}      # cheaper than two 10-day ones (20)
    assert names(tolls.cover_days(list(range(1, 12)), [TEN, cheap_month])) == ["30-day"]
    # at 25 the two 10-day vignettes (10 + 10) are the cheaper way to cover 11 days
    assert names(tolls.cover_days(list(range(1, 12)), [TEN, THIRTY])) == ["10-day", "10-day"]


def test_duplicate_and_unsorted_days_are_fine_and_no_options_means_nothing_to_buy():
    assert names(tolls.cover_days([3, 1, 1, 2], [TEN])) == ["10-day"]
    assert tolls.cover_days([1, 2], []) == []
    assert tolls.cover_days([], [TEN]) == []


# ---------- distance from a point to a road ----------

def test_near_line_uses_about_400_metres():
    road = [[19.0, 46.0], [20.0, 46.0]]
    assert tolls._near_line([19.5, 46.0], road)
    assert tolls._near_line([19.5, 46.003], road)           # ~330 m north
    assert not tolls._near_line([19.5, 46.01], road)        # ~1.1 km north
    assert not tolls._near_line([21.0, 46.0], road)         # far beyond the end


def test_segment_distance_is_to_the_end_point_beyond_the_segment():
    d = tolls._seg_km([20.01, 46.0], [19.0, 46.0], [20.0, 46.0])
    assert 0.7 < d < 0.8                                    # 0.01 deg of longitude at 46N is ~0.77 km
    assert tolls._seg_km([19.5, 46.0], [19.5, 46.0], [19.5, 46.0]) == 0     # a zero-length segment does not crash


# ---------- importing prices ----------

def row(i, price, **over):
    return {"id": i, "country_code": "hu", "type": "vignette", "name": f"{i}-day vignette", "price_eur": price,
            "price_local": None, "currency": "EUR", "info": None, "lat": None, "lng": None, **over}


def test_first_import_is_the_baseline_nothing_to_review(db_env):
    with db_env.Session() as db:
        res = tolls.apply_import(db, [row(10, 20.0), row(30, 40.0)])
        assert res == {"count": 2, "new": 2, "changed": 0, "gone": 0}
        items = db.query(TollItem).all()
        assert all(t.reviewed for t in items) and {t.country for t in items} == {"HU"}


def test_changed_price_keeps_the_old_one_and_goes_to_review(db_env):
    with db_env.Session() as db:
        tolls.apply_import(db, [row(10, 20.0)])
        res = tolls.apply_import(db, [row(10, 22.5)])
        t = db.query(TollItem).one()
        assert res["changed"] == 1 and t.price_eur == 22.5 and t.prev_price_eur == 20.0 and t.reviewed is False
        assert tolls.apply_import(db, [row(10, 22.5)])["changed"] == 0         # the same price again is no change


def test_new_item_after_the_baseline_needs_review(db_env):
    with db_env.Session() as db:
        tolls.apply_import(db, [row(10, 20.0)])
        res = tolls.apply_import(db, [row(10, 20.0), row(20, 30.0)])
        assert res["new"] == 1
        assert db.query(TollItem).filter(TollItem.source_id == 20).one().reviewed is False


def test_item_missing_from_the_source_is_marked_gone_and_comes_back(db_env):
    with db_env.Session() as db:
        tolls.apply_import(db, [row(10, 20.0), row(20, 30.0)])
        assert tolls.apply_import(db, [row(10, 20.0)])["gone"] == 1
        assert db.query(TollItem).filter(TollItem.source_id == 20).one().gone is True
        tolls.apply_import(db, [row(10, 20.0), row(20, 30.0)])
        assert db.query(TollItem).filter(TollItem.source_id == 20).one().gone is False


def test_rows_without_id_country_or_type_are_skipped(db_env):
    with db_env.Session() as db:
        res = tolls.apply_import(db, [row(None, 1.0), row(11, 1.0, country_code=""), row(12, 1.0, type=None), row(13, 5.0)])
        assert res["count"] == 1 and db.query(TollItem).count() == 1


def test_admin_price_and_hidden_flag_survive_a_reimport(db_env):
    with db_env.Session() as db:
        tolls.apply_import(db, [row(10, 20.0)])
        t = db.query(TollItem).one()
        t.override_price_eur, t.hidden = 18.0, True
        db.commit()
        tolls.apply_import(db, [row(10, 25.0)])
        t = db.query(TollItem).one()
        assert t.override_price_eur == 18.0 and t.hidden is True and t.price_eur == 25.0


# ---------- the estimate for a trip ----------

# Subotica (Serbia) -> Szeged (Hungary): crosses the border; the middle of the straight line lies on the road
SUBOTICA, SZEGED = [19.67, 46.10], [20.15, 46.25]
MIDDLE = [(SUBOTICA[0] + SZEGED[0]) / 2, (SUBOTICA[1] + SZEGED[1]) / 2]


def add(db, **kw):
    kw.setdefault("source", "fpeu")
    kw.setdefault("source_id", add.n)
    add.n += 1
    db.add(TollItem(**kw))
    db.commit()


add.n = 1000


def test_estimate_picks_the_cheapest_vignette_for_the_countries_on_the_road(db_env):
    with db_env.Session() as db:
        add(db, country="HU", type="vignette", name="10-day vignette", price_eur=20.0)
        add(db, country="HU", type="vignette", name="Annual vignette", price_eur=60.0)
        add(db, country="HU", type="vignette", name="Weekend vignette", price_eur=5.0)      # not usable
        res = tolls.estimate(db, [{"day": 1, "coords": [SUBOTICA, SZEGED]}])
        hu = next(v for v in res["vignettes"] if v["cc"] == "HU")
        assert hu["cost_eur"] == 20.0 and hu["days"] == [1] and [c["name"] for c in hu["chosen"]] == ["10-day vignette"]
        assert res["total_eur"] == 20.0


def test_estimate_uses_the_admin_price_and_ignores_hidden_and_gone_items(db_env):
    with db_env.Session() as db:
        add(db, country="HU", type="vignette", name="10-day vignette", price_eur=20.0, override_price_eur=17.5)
        add(db, country="HU", type="vignette", name="1-day vignette", price_eur=1.0, hidden=True)
        add(db, country="HU", type="vignette", name="2-day vignette", price_eur=2.0, gone=True)
        res = tolls.estimate(db, [{"day": 1, "coords": [SUBOTICA, SZEGED]}])
        assert res["total_eur"] == 17.5


def test_estimate_two_days_in_a_country_far_apart_buys_two_vignettes(db_env):
    with db_env.Session() as db:
        add(db, country="HU", type="vignette", name="10-day vignette", price_eur=20.0)
        add(db, country="HU", type="vignette", name="30-day vignette", price_eur=70.0)
        legs = [{"day": 1, "coords": [SUBOTICA, SZEGED]}, {"day": 25, "coords": [SZEGED, SUBOTICA]}]
        hu = next(v for v in tolls.estimate(db, legs)["vignettes"] if v["cc"] == "HU")
        assert hu["days"] == [1, 25] and hu["cost_eur"] == 40.0


def test_estimate_has_nothing_for_countries_without_data(db_env):
    with db_env.Session() as db:
        res = tolls.estimate(db, [{"day": 1, "coords": [SUBOTICA, SZEGED]}])
        assert res["vignettes"] == [] and res["crossings"] == [] and res["total_eur"] == 0
        assert res["attribution"]["text"] == "Data: fuel-prices.eu, CC BY 4.0"      # the licence requires it next to the numbers


def test_estimate_counts_tunnels_and_bridges_on_the_route_only(db_env):
    with db_env.Session() as db:
        add(db, country="HU", type="tunnel", name="On the road", price_eur=4.0, lat=MIDDLE[1], lng=MIDDLE[0])
        add(db, country="HU", type="bridge", name="5 km away", price_eur=9.0, lat=MIDDLE[1] + 0.05, lng=MIDDLE[0])
        add(db, country="HU", type="tunnel", name="No price", price_eur=None, lat=MIDDLE[1], lng=MIDDLE[0])
        add(db, country="HU", type="tunnel", name="Hidden", price_eur=7.0, lat=MIDDLE[1], lng=MIDDLE[0], hidden=True)
        res = tolls.estimate(db, [{"day": 3, "coords": [SUBOTICA, SZEGED]}])
        assert [(c["name"], c["day"]) for c in res["crossings"]] == [("On the road", 3)]
        assert res["total_eur"] == 4.0


# ---------- Serbian motorway prices (official price list, entry/exit) ----------

def k(rsd, eur):
    """A price row for the passenger car category (K1); the other categories are not used by the calculation."""
    cat = {c: 0.0 for c in tolls_rs.CATS}
    return dict(rsd={**cat, "K1": rsd}, eur={**cat, "K1": eur})


def price_list(blocks):
    return json.dumps({"valid_from": "1 July 2026", "blocks": blocks})


def rs_row(name, rsd, eur):
    return {"name": name, "key": tolls_rs.station_key(name), **k(rsd, eur)}


# the road passes these toll stations, in this order (lon, lat) - same points as data/rs_toll_stations.json
SUBOTICA_ST, NOVI_SAD_ST, STARA_PAZOVA_ST = [19.73392, 46.02107], [19.89066, 45.28806], [20.20138, 45.0065]
RS_ROUTE = [SUBOTICA_ST, NOVI_SAD_ST, STARA_PAZOVA_ST]


def rs_list(db, rows, active=True, origin="Subotica"):
    db.add(TollPriceList(country="RS", sha256="x" * 64, valid_from="1 July 2026", active=active,
                         data=price_list([{"origin": origin, "section": "Test section", "rows": rows}])))
    db.commit()


def test_rs_price_is_the_difference_between_exit_and_entry(db_env):
    with db_env.Session() as db:
        rs_list(db, [rs_row("Novi Sad", 500, 4.3), rs_row("Stara Pazova", 850, 7.5)])
        res = tolls_rs.trip_tolls(db, [{"day": 2, "coords": RS_ROUTE}])
        assert len(res["runs"]) == 1
        run = res["runs"][0]
        assert (run["rsd"], run["eur"], run["day"]) == (850, 7.5, 2)
        assert res["total_rsd"] == 850 and res["total_eur"] == 7.5


def test_rs_joining_the_motorway_in_the_middle_is_the_difference_of_the_two_prices(db_env):
    with db_env.Session() as db:
        rs_list(db, [rs_row("Novi Sad", 500, 4.3), rs_row("Stara Pazova", 850, 7.5)])
        res = tolls_rs.trip_tolls(db, [{"day": 1, "coords": RS_ROUTE[1:]}])
        assert res["total_rsd"] == 350 and res["total_eur"] == 3.2
        assert res["runs"][0]["from"] == "Novi Sad" and res["runs"][0]["to"] == "Stara Pazova"


def test_rs_price_is_the_same_driving_the_other_way(db_env):
    with db_env.Session() as db:
        rs_list(db, [rs_row("Novi Sad", 500, 4.3), rs_row("Stara Pazova", 850, 7.5)])
        res = tolls_rs.trip_tolls(db, [{"day": 1, "coords": list(reversed(RS_ROUTE))}])
        assert res["total_rsd"] == 850 and res["total_eur"] == 7.5


def test_rs_leaving_the_motorway_early_costs_less(db_env):
    with db_env.Session() as db:
        rs_list(db, [rs_row("Novi Sad", 500, 4.3), rs_row("Stara Pazova", 850, 7.5)])
        res = tolls_rs.trip_tolls(db, [{"day": 1, "coords": RS_ROUTE[:2]}])
        assert res["total_rsd"] == 500 and res["total_eur"] == 4.3


def test_rs_a_single_station_is_no_trip_and_costs_nothing(db_env):
    with db_env.Session() as db:
        rs_list(db, [rs_row("Novi Sad", 500, 4.3)])
        res = tolls_rs.trip_tolls(db, [{"day": 1, "coords": [[19.70, 46.05], SUBOTICA_ST]}])
        assert res["runs"] == [] and res["total_rsd"] == 0


def test_rs_each_leg_is_priced_on_its_own_day(db_env):
    with db_env.Session() as db:
        rs_list(db, [rs_row("Novi Sad", 500, 4.3), rs_row("Stara Pazova", 850, 7.5)])
        legs = [{"day": 1, "coords": RS_ROUTE}, {"day": 4, "coords": list(reversed(RS_ROUTE))}]
        res = tolls_rs.trip_tolls(db, legs)
        assert [r["day"] for r in res["runs"]] == [1, 4] and res["total_eur"] == 15.0


def test_rs_without_an_active_price_list_there_is_no_estimate(db_env):
    with db_env.Session() as db:
        assert tolls_rs.trip_tolls(db, [{"day": 1, "coords": RS_ROUTE}]) is None
        rs_list(db, [rs_row("Novi Sad", 500, 4.3)], active=False)
        assert tolls_rs.trip_tolls(db, [{"day": 1, "coords": RS_ROUTE}]) is None


def test_estimate_adds_serbian_motorway_tolls_to_the_total(db_env):
    with db_env.Session() as db:
        rs_list(db, [rs_row("Novi Sad", 500, 4.3), rs_row("Stara Pazova", 850, 7.5)])
        res = tolls.estimate(db, [{"day": 1, "coords": RS_ROUTE}])
        rs = next(t for t in res["road_tolls"] if t["country"] == "RS")
        assert rs["total_eur"] == 7.5 and res["total_eur"] == 7.5


# ---------- reading the Serbian price list (PDF text -> prices) ----------

def test_numbers_in_the_price_list():
    assert tolls_rs._num("850") == 850.0
    assert tolls_rs._num("1.010") == 1010.0              # thousands separator
    assert tolls_rs._num("7,50") == 7.5
    assert tolls_rs._num("Beograd") is None and tolls_rs._num("") is None


@pytest.mark.parametrize("name, key", [
    ("Beograd", "BEOGRAD"),
    ("Niš Jug", "NIS JUG"),
    ("Niš South", "NIS JUG"),                           # English names of the price list map to the Serbian ones
    ("Kruševac East", "KRUSEVAC ISTOK"),
    ("Bela Palank", "BELA PALANKA"),                    # a typo in the official file
    ("  Stara   Pazova ", "STARA PAZOVA"),
])
def test_station_names_are_normalised(name, key):
    assert tolls_rs.station_key(name) == key


def _lines(blocks=4, rows=5, k1=850):
    """What pdfplumber would give for the price list: lines of (x, word)."""
    out = [[(0, "Valid"), (40, "as:"), (80, "1"), (100, "July"), (140, "2026")]]
    for b in range(blocks):
        out.append([(0, f"ORIGIN{'X' * b}".replace("X", "A"))])
        out.append([(0, "Section:"), (60, f"Part {b}")])
        for r in range(rows):
            price = f"{k1:,}".replace(",", ".")                 # the list writes 25.000 for twenty-five thousand
            nums_left = [(100 + 20 * i, price if i == 1 else str(500 + i)) for i in range(5)]
            nums_right = [(400 + 20 * i, "7,50" if i == 1 else f"4,{10 + i}") for i in range(5)]
            out.append(nums_left + [(300, f"Station"), (330, f"S{b}{r}")] + nums_right)
    return out


def test_price_list_lines_are_parsed_into_sections_and_rows():
    parsed = tolls_rs.parse_lines(_lines())
    assert parsed["valid_from"] == "1 July 2026" and len(parsed["blocks"]) == 4
    row = parsed["blocks"][0]["rows"][0]
    assert row["name"] == "Station S00" and row["rsd"]["K1"] == 850.0 and row["eur"]["K1"] == 7.5
    assert tolls_rs.validate(parsed) == []


def test_validation_catches_a_broken_price_list():
    assert tolls_rs.validate(tolls_rs.parse_lines(_lines(blocks=2)))                    # too few sections
    assert tolls_rs.validate(tolls_rs.parse_lines(_lines(rows=2)))                      # too few stations in a section
    problems = tolls_rs.validate(tolls_rs.parse_lines(_lines(k1=25000)))
    assert any("implausible" in p for p in problems)                                    # price out of range


def test_every_station_of_the_shipped_price_data_has_coordinates():
    st = tolls_rs.stations()
    assert len(st) > 50 and all(pts and all(-90 <= p[0] <= 90 and -180 <= p[1] <= 180 for p in pts) for pts in st.values())


# ---------- all country modules look the same from outside ----------

def test_every_country_module_has_the_same_interface():
    providers = tolls.road_toll_providers()
    assert {"RS", "HR", "BA", "IT", "FR", "NO", "GR", "MK", "AL", "ME"} <= set(providers)
    names = []
    for cc, mod in providers.items():
        for attr in ("check", "active_list", "trip_tolls", "summary", "missing_coords"):
            assert callable(getattr(mod, attr, None)), f"{cc}: {attr} is missing"
        assert isinstance(mod.IMPORT_NAME, str) and mod.IMPORT_NAME
        names.append(mod.IMPORT_NAME)
    assert len(names) == len(set(names)), "two countries share one import name"
