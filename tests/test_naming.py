from datetime import UTC, datetime

from tgdl.naming import clean, file_name, numbered

WHEN = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)


def test_clean():
    assert clean('a/b:c*d?e"f<g>h|i') == "a_b_c_d_e_f_g_h_i"
    assert clean("  spaced   out  ") == "spaced out"
    assert clean("...hidden") == "hidden"
    assert clean("\ufeffbom\u200fmark") == "bommark"
    assert clean("line\nbreak\ttab") == "line_break_tab"


def test_clean_truncates_by_bytes_not_characters():
    result = clean("অ" * 200)  # three bytes each
    assert len(result.encode()) <= 220


def test_file_name_keeps_extension():
    assert file_name("My Movie.mkv", "", "video", "video/x-matroska", WHEN, 5) == "My Movie.mkv"


def test_file_name_number_is_not_extension():
    name = file_name("Lesson 1.2", "", "video", "video/mp4", WHEN, 5)
    assert name == "Lesson 1.2.mp4"


def test_file_name_complete_suffix_kept():
    name = file_name("backup.zip.001", "", "file", "application/zip", WHEN, 5)
    assert name == "backup.zip.001"


def test_file_name_from_caption():
    name = file_name("", "First line\nsecond", "video", "video/mp4", WHEN, 5)
    assert name == "First line.mp4"


def test_file_name_fallback():
    assert file_name("", "", "audio", "audio/mpeg", WHEN, 9) == "audio_2026-01-02_9.mp3"


def test_numbered():
    assert numbered("a.mp4", "5") == "a (5).mp4"
    assert numbered("noext", "5") == "noext (5)"
