from jam.chart import load_chart, parse_key
from jam.scales import SCALES, chord_info, degree_semitones, key_scales, scale


def names(s):
    return [n["name"] for n in s["notes"]]


def test_degrees():
    assert degree_semitones("b3") == 3
    assert degree_semitones("#4") == 6
    assert degree_semitones("b7") == 10
    assert degree_semitones("#2") == 3


def test_a_blues_scales():
    key = parse_key("A")
    assert names(scale("minor_pentatonic", 9, key)) == ["A", "C", "D", "E", "G"]
    assert names(scale("blues", 9, key)) == ["A", "C", "D", "Eb", "E", "G"]
    assert names(scale("lydian", 0, parse_key("C")))[3] == "F#"
    assert names(scale("major_pentatonic", 9, key)) == ["A", "B", "C#", "E", "F#"]


def test_flat_key_spelling():
    key = parse_key("Bb")
    assert names(scale("mixolydian", 10, key)) == ["Bb", "C", "D", "Eb", "F", "G", "Ab"]


def test_chord_scale_follows_quality():
    chart = load_chart("1625", parse_key("C"))
    infos = {b.label: chord_info(b.chord_at(0), chart.key) for b in chart.bars}
    assert infos["Cmaj7"]["scales"][0]["id"] == "major"
    assert infos["Am7"]["scales"][0]["id"] == "dorian"
    assert infos["G7"]["scales"][0]["id"] == "mixolydian"
    assert infos["G7"]["tone_names"] == ["G", "B", "D", "F"]
    # Each chord offers a pentatonic for following the changes.
    for info in infos.values():
        assert any(s["category"] == "pentatonic" for s in info["scales"])


def test_chord_tones_are_in_their_chord_scale():
    for form in ("blues12", "minorblues", "1625", "vamp", "funkvamp"):
        chart = load_chart(form, parse_key("E"))
        for bar in chart.bars:
            info = chord_info(bar.chord_at(0), chart.key)
            pcs = {n["pc"] for n in info["scales"][0]["notes"]}
            assert set(info["tones"]) <= pcs, (form, bar.label)


def test_key_scales_from_chart():
    chart = load_chart("blues12", parse_key("E"))
    ks = key_scales(chart, list(chart.scales))
    assert [s["id"] for s in ks] == ["blues", "minor_pentatonic", "major_pentatonic", "mixolydian"]
    assert ks[0]["name"] == "E blues scale"


def test_every_scale_parses():
    key = parse_key("C")
    for sid in SCALES:
        s = scale(sid, 0, key)
        assert s["notes"][0]["degree"] == "1"
        assert len({n["pc"] for n in s["notes"]}) == len(s["notes"])
