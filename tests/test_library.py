"""`Library` reading the committed examples in moves/, and saving and checking files in a temporary folder."""

from pathlib import Path

import pytest

from odd_nexarm.motion import Library, LibraryError, Step

REST = (2029, 2078, 2032, 2113, 2048, 2048)
LOOK_LEFT = (2179, 2078, 2032, 2113, 2048, 2048)
FOLDED = (2032, 2450, 1024, 1400, 2049, 2047)
"""The committed rest pose, folded low so the arm holds itself easily."""


def test_the_committed_examples_load_with_pose_names_replaced_by_counts() -> None:
    library = Library()
    assert (library.poses(), library.sequences(), library.pose("rest"), library.sequence("look-around")) == (
        ["look-left", "ready", "rest"],
        ["look-around"],
        FOLDED,
        [Step(LOOK_LEFT, 2.0, pause_s=1.0), Step(FOLDED, 2.0)],
    )


def test_a_saved_pose_and_sequence_read_back_the_same_and_are_plain_json(tmp_path: Path) -> None:
    library = Library(tmp_path)
    wave = (2100, None, None, None, None, None)
    library.save_pose("wave", wave)
    library.save_sequence("wave-twice", [Step(wave, 1.5, pause_s=0.5), Step(REST, 2)])
    assert (library.pose("wave"), library.sequence("wave-twice")) == (
        wave,
        [Step(wave, 1.5, pause_s=0.5), Step(REST, 2)],
    )
    assert (tmp_path / "poses" / "wave.json").read_text() == "[2100, null, null, null, null, null]\n"
    assert (tmp_path / "sequences" / "wave-twice.json").read_text() == (
        "[\n"
        '  {"counts": [2100, null, null, null, null, null], "duration_s": 1.5, "pause_s": 0.5},\n'
        '  {"counts": [2029, 2078, 2032, 2113, 2048, 2048], "duration_s": 2, "pause_s": 0.0}\n'
        "]\n"
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("[2029, 2078]", "expected one value for each of the 6 servos, got 2"),
        ("[5000, null, null, null, null, null]", "servo 1 target 5000 is outside its safe range 0..4095"),
        ('["2029", null, null, null, null, null]', "expected a whole count or null, got '2029'"),
        ("[2029.5, null, null, null, null, null]", "expected a whole count or null, got 2029.5"),
        ('{"base": 2029}', "expected a list of six counts, got {'base': 2029}"),
        ("[2029,", "not valid JSON, Expecting value: line 1 column 7 (char 6)"),
    ],
)
def test_a_bad_pose_file_is_refused_with_its_path_and_the_reason(tmp_path: Path, text: str, reason: str) -> None:
    (tmp_path / "poses").mkdir()
    (tmp_path / "poses" / "bad.json").write_text(text)
    with pytest.raises(LibraryError) as raised:
        Library(tmp_path).pose("bad")
    assert str(raised.value) == f"{tmp_path / 'poses' / 'bad.json'}: {reason}"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ('[{"pose": "rest", "duration_s": -1}]', "a step needs times of 0 s or more, not -1 s and 0 s"),
        ('[{"pose": "rest"}]', "duration_s and pause_s must be numbers of seconds, got {'pose': 'rest'}"),
        (
            '[{"pose": "rest", "counts": [2029, null, null, null, null, null], "duration_s": 1}]',
            (
                "a step needs a pose or counts, not both, and duration_s, got "
                "{'pose': 'rest', 'counts': [2029, None, None, None, None, None], 'duration_s': 1}"
            ),
        ),
        ('{"pose": "rest"}', "expected a list of steps"),
    ],
)
def test_a_bad_sequence_file_is_refused_with_its_path_and_the_reason(tmp_path: Path, text: str, reason: str) -> None:
    Library(tmp_path).save_pose("rest", REST)
    (tmp_path / "sequences").mkdir()
    (tmp_path / "sequences" / "bad.json").write_text(text)
    with pytest.raises(LibraryError) as raised:
        Library(tmp_path).sequence("bad")
    assert str(raised.value) == f"{tmp_path / 'sequences' / 'bad.json'}: {reason}"


def test_a_sequence_naming_a_missing_pose_is_refused(tmp_path: Path) -> None:
    (tmp_path / "sequences").mkdir()
    (tmp_path / "sequences" / "lost.json").write_text('[{"pose": "nowhere", "duration_s": 1}]')
    with pytest.raises(LibraryError) as raised:
        Library(tmp_path).sequence("lost")
    assert str(raised.value) == f"{tmp_path / 'poses' / 'nowhere.json'} does not exist"


@pytest.mark.parametrize("name", ["../rest", "Rest", "look_left", "", "a--b"])
def test_a_name_that_is_not_lowercase_words_and_hyphens_is_refused_before_any_file_is_touched(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(LibraryError) as raised:
        Library(tmp_path).save_pose(name, REST)
    assert (str(raised.value), list(tmp_path.iterdir())) == (
        f"{name!r} is not a name. Use lowercase letters, digits, and single hyphens.",
        [],
    )


def test_saving_a_pose_outside_a_safe_range_writes_nothing(tmp_path: Path) -> None:
    with pytest.raises(LibraryError) as raised:
        Library(tmp_path).save_pose("reach", (2029, 2078, 2032, 2113, 2048, 4200))
    assert (str(raised.value), list(tmp_path.iterdir())) == (
        "reach: servo 6 target 4200 is outside its safe range 0..4095",
        [],
    )
