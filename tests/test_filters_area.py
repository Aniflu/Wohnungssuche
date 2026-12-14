from collector.filters import area_match

def test_empty_or_missing_plz_list_matches_everything():
    assert area_match("12345", 2, {"name": "t"})
    assert area_match("12345", 2, {"name": "t", "plz": []})

def test_plz_list_as_text_or_number():
    assert area_match("10437", 3, {"plz": ["10437"]})
    assert area_match("10437", 3, {"plz": [10437]})
    assert area_match(10437, 3, {"plz": ["10437"]})
    assert not area_match("10965", 3, {"plz": ["10437"]})

def test_room_bounds_and_unknown_rooms():
    s = {"min_rooms": 3, "max_rooms": 4}
    assert area_match("1", 3, s) and area_match("1", 4, s)
    assert not area_match("1", 2.5, s) and not area_match("1", 5, s)
    assert area_match("1", None, s)
