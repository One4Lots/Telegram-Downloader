import pytest

from tgdl.errors import TgdlError
from tgdl.partial import Partial


def test_resume_after_restart(tmp_path):
    partial = Partial(tmp_path, "doc1", 25, 10)
    partial.write(0, b"0123456789")
    partial.write(2, b"uvwxy")
    partial.save_map()
    partial.close()

    again = Partial(tmp_path, "doc1", 25, 10)
    assert again.missing() == [1]
    assert again.done_bytes == 15
    again.write(1, b"abcdefghij")
    out = again.finish(tmp_path / "out", iter(["f.bin"]))
    again.close()
    assert out.read_bytes() == b"0123456789abcdefghijuvwxy"
    assert not list((tmp_path / ".tgdl").glob("doc1.*"))


def test_wrong_size_map_is_discarded(tmp_path):
    partial = Partial(tmp_path, "doc1", 25, 10)
    partial.write(0, b"0123456789")
    partial.save_map()
    partial.close()
    other = Partial(tmp_path, "doc1", 30, 10)
    assert other.missing() == [0, 1, 2]
    other.close()


def test_second_writer_refused(tmp_path):
    partial = Partial(tmp_path, "doc1", 10, 10)
    with pytest.raises(TgdlError):
        Partial(tmp_path, "doc1", 10, 10)
    partial.close()
    reopened = Partial(tmp_path, "doc1", 10, 10)  # free again after close
    reopened.close()


def test_finish_picks_free_name(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "f.bin").write_bytes(b"old")
    partial = Partial(tmp_path, "doc1", 3, 10)
    partial.write(0, b"new")
    out = partial.finish(folder, iter(["f.bin", "f (2).bin"]))
    partial.close()
    assert out.name == "f (2).bin"
    assert (folder / "f.bin").read_bytes() == b"old"
