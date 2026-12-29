import iri2026.times as time_profile
import iri2026.latitude as lat_profile
import iri2026.altitude as alt_profile


def test_latitude():
    lat_profile.main("2012-01-01", 300, (-60, 60, 2.0), -148)


def test_time():
    time_profile.main(("2012-01-01", "2012-01-02", 1.0), (100, 200, 20), 65, -148)


def test_alt():
    alt_profile.main("2012-01-01", (80, 1000, 10), 65, -148)


def test_f1_model():
    """f1_model reaches the driver through each script; by default 16 and 17 UT have an F1 layer"""
    time = "2014-11-21T16"
    glat, glon = -11.95, -76.77

    iono = [
        lat_profile.main(time, 300, (glat, glat + 1, 2.0), glon, f1_model="none"),
        time_profile.main(
            (time, "2014-11-21T18", 1.0), (100, 200, 20), glat, glon, f1_model="none"
        ),
        alt_profile.main(time, (80, 1000, 10), glat, glon, f1_model="none"),
    ]
    for i in iono:
        assert i.attrs["f1_model"] == "none"
        assert (i.hmF1 <= 0).all()
