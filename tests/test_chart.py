import pytest

from jam.chart import available_forms, load_chart, parse_key


def labels(form, key):
    return [b.label for b in load_chart(form, parse_key(key)).bars]


def test_blues_in_a_and_e():
    assert labels("blues12", "A") == ["A7", "D7", "A7", "A7", "D7", "D7", "A7", "A7",
                                      "E7", "D7", "A7", "E7"]
    assert labels("blues12", "E") == ["E7", "A7", "E7", "E7", "A7", "A7", "E7", "E7",
                                      "B7", "A7", "E7", "B7"]


def test_flat_keys_spell_with_flats():
    assert labels("blues12", "Bb")[:2] == ["Bb7", "Eb7"]
    assert labels("blues12", "Db")[8] == "Ab7"


@pytest.mark.parametrize("tonic", ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"])
def test_every_key_loads(tonic):
    chart = load_chart("blues12", parse_key(tonic))
    assert len(chart) == 12
    assert chart.bars[0].chord_at(0).root == parse_key(tonic).tonic


def test_minor_key_switches_to_minor_blues():
    chart = load_chart("blues12", parse_key("Am"))
    assert chart.form_id == "minorblues"
    assert [b.label for b in chart.bars][:3] == ["Am7", "Dm7", "Am7"]
    assert chart.bars[8].label == "F7"


def test_lowercase_numerals_are_minor():
    assert labels("1625", "C") == ["Cmaj7", "Am7", "Dm7", "G7"]


def test_parse_key_variants():
    assert parse_key("C minor").minor and parse_key("C minor").tonic == 0
    assert parse_key("Ebm").tonic == 3 and parse_key("Ebm").minor
    assert parse_key("F#").tonic == 6 and not parse_key("F#").minor
    with pytest.raises(ValueError):
        parse_key("H")


def test_split_bars(tmp_path):
    (tmp_path / "t.yaml").write_text('bars: "ii7 V7 | I6:3 VI7:1"\n')
    chart = load_chart("t", parse_key("C"), charts_dir=tmp_path)
    b0, b1 = chart.bars
    assert [s.beats for s in b0.slots] == [2, 2]
    assert b0.chord_at(3).name == "G7"
    assert [s.beats for s in b1.slots] == [3, 1]
    assert b1.chord_at(3).name == "A7"


def test_mvp_forms_present():
    assert {"blues12", "minorblues", "vamp", "1625"} <= set(available_forms())
