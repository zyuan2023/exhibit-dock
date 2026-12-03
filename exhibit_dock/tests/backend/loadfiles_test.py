import pytest

from exhibit_dock.backend import loadfiles


def test_dat_is_concordance_shaped_and_reads_back() -> None:
    rows = [
        {"BEGBATES": "ABC0000001", "SUBJECT": "Line one\r\nLine two", "FROM": "Zoë <z@x.example>"},
        {"BEGBATES": "ABC0000002", "SUBJECT": "=SUM(1+1)", "CC": ""},
    ]  # fmt: skip
    written = loadfiles.dat(rows)
    assert written.data.startswith("﻿".encode())
    text = written.data.decode("utf-8-sig")
    assert text.endswith("\r\n") and text.count("\r\n") == 3
    first = text.split("\r\n")[0]
    assert first.startswith("þBEGBATESþ\u0014þENDBATESþ")
    assert "Line one®Line two" in text
    header, back = loadfiles.read_dat(written.data)
    assert header == list(loadfiles.FIELDS)
    assert back[0]["SUBJECT"] == "Line one\nLine two"
    assert back[0]["FROM"] == "Zoë <z@x.example>"
    assert back[1]["SUBJECT"] == "=SUM(1+1)" and back[1]["ENDBATES"] == ""
    assert written.replaced == 0


def test_a_delimiter_inside_a_value_is_replaced_and_counted() -> None:
    written = loadfiles.dat([{"SUBJECT": "þorn and \u0014 here"}])
    assert written.replaced == 1
    _, rows = loadfiles.read_dat(written.data)
    assert rows[0]["SUBJECT"] == "�orn and � here"


def test_a_broken_dat_is_refused() -> None:
    with pytest.raises(loadfiles.LoadFileError):
        loadfiles.read_dat("þAþ\u0014þBþ\r\nþ1þ\r\n".encode())
    with pytest.raises(loadfiles.LoadFileError):
        loadfiles.read_dat("þAþ\r\nno quotes\r\n".encode())
    with pytest.raises(loadfiles.LoadFileError):
        loadfiles.read_dat(b"")


def test_opt_marks_the_first_page_of_each_document() -> None:
    rows = [
        loadfiles.OptRow("ABC0000001", "VOL1", loadfiles.windows_path("IMAGES", "0001", "ABC0000001.tif"), True, 2),
        loadfiles.OptRow("ABC0000002", "VOL1", loadfiles.windows_path("IMAGES", "0001", "ABC0000002.tif"), False, 0),
        loadfiles.OptRow("ABC0000003", "VOL1", loadfiles.windows_path("IMAGES", "0001", "ABC0000003.jpg"), True, 1),
    ]  # fmt: skip
    data = loadfiles.opt(rows)
    assert data.decode().split("\r\n")[:3] == [
        "ABC0000001,VOL1,IMAGES\\0001\\ABC0000001.tif,Y,,,2",
        "ABC0000002,VOL1,IMAGES\\0001\\ABC0000002.tif,,,,",
        "ABC0000003,VOL1,IMAGES\\0001\\ABC0000003.jpg,Y,,,1",
    ]
    assert loadfiles.read_opt(data) == rows
    assert loadfiles.posix_path(rows[0].path) == "IMAGES/0001/ABC0000001.tif"
    with pytest.raises(loadfiles.LoadFileError):
        loadfiles.read_opt(b"A,B,C\r\n")
