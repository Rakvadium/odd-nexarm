"""`Scenes`, saved in a temporary folder."""

from pathlib import Path

import pytest

from odd_nexarm.scenes import SceneError, Scenes


def test_a_saved_scene_reads_back_with_its_notes_and_pictures(tmp_path: Path) -> None:
    scenes = Scenes(tmp_path)
    scene = scenes.save("start", "red die at x 372, y 3", {"LongSide": b"long", "ShortSide": b"short"})
    assert (scene.name, scene.notes, scene.cameras) == ("start", "red die at x 372, y 3", ["LongSide", "ShortSide"])
    assert scenes.picture("start", "ShortSide") == b"short"
    assert scenes.names() == ["start"]


def test_saving_again_replaces_the_scene_and_its_pictures(tmp_path: Path) -> None:
    scenes = Scenes(tmp_path)
    scenes.save("start", "first", {"LongSide": b"a", "ShortSide": b"b"})
    scene = scenes.save("start", "second", {"LongSide": b"c"})
    assert (scene.notes, scene.cameras) == ("second", ["LongSide"])


def test_a_missing_scene_names_the_scenes_there_are(tmp_path: Path) -> None:
    scenes = Scenes(tmp_path)
    scenes.save("start", "", {})
    with pytest.raises(SceneError, match="no scene named done. The scenes are start."):
        scenes.get("done")


@pytest.mark.parametrize("name", ["Start", "../up", "two  words", ""])
def test_a_bad_name_is_refused_before_anything_is_written(tmp_path: Path, name: str) -> None:
    with pytest.raises(SceneError, match="is not a name"):
        Scenes(tmp_path).save(name, "", {"LongSide": b"x"})
    assert list(tmp_path.iterdir()) == []
