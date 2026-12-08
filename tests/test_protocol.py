import pytest

from barsys import protocol as p


def test_station_index():
    assert p.station_index("a") == 1
    assert p.station_index(" F ") == 6
    with pytest.raises(ValueError):
        p.station_index("G")


def test_build_pour_pads_to_15_fields():
    cmd = p.build_pour([("A", 45), ("C", 30)])
    assert cmd == "200,1,45,3,30" + ",0" * 10
    assert len(cmd.split(",")) == p.FRAME_FIELDS


def test_build_pour_skips_zero_and_keeps_fractions():
    assert p.build_pour([("B", 0), ("D", 12.5)]).startswith("200,4,12.5,0")


def test_build_pour_rejects_empty_and_too_many():
    with pytest.raises(ValueError):
        p.build_pour([("A", 0)])
    with pytest.raises(ValueError):
        p.build_pour([(s, 10) for s in "ABCDEFABC"])


def test_build_flush():
    assert p.build_flush("e", 750) == "227,5,750"


@pytest.mark.parametrize("raw, phase", [
    ("217,402", p.Phase.WAITING_GLASS),
    ("217,401", p.Phase.POURING),
    ("221,402", p.Phase.REMOVE_GLASS),
    ("221,401", p.Phase.DONE),
    ("202,409", p.Phase.CANCELLED),
    ("200,401", p.Phase.IDLE),
])
def test_parse_known_replies(raw, phase):
    assert p.parse_reply(raw).phase is phase


def test_parse_reports_are_informational():
    assert p.parse_reply("222,224,1,2,3").phase is None
    assert p.parse_reply("231,1,500").phase is None


def test_station_events():
    assert p.station_event("218,2,401") == p.StationEvent("B", "active")
    assert p.station_event("227,3,401") == p.StationEvent("C", "done")
    assert p.station_event("227,9,401") is None
    assert p.station_event("hello") is None


def test_clean_reply_strips_control_bytes():
    assert p.clean_reply(b"\x00217,402\r\n") == "217,402"


def test_device_type_from_name():
    assert p.device_type("BARSYS_360B0001") is p.DeviceType.BARSYS_360
    assert p.device_type(None) is p.DeviceType.UNKNOWN
