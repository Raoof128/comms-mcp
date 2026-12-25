"""R-CAT1: ``comms media stage`` puts one file through the two staging tools."""

import argparse
import hashlib

import pytest

from comms.cli import build_parser
from comms.cli_commands.media import StageRefused, stage
from comms.runtime.tool_calls import OWNER_CLIENT
from comms.services.uploads import CHUNK_MAX, StagedMedia


def _daemon(staged):
    def call(tool, a):
        if tool == "comms_media_stage_begin":
            return staged.begin(OWNER_CLIENT, a["mime"], a["size"], a["sha256"])
        return staged.chunk(OWNER_CLIENT, a["upload"], a["seq"], a["data_b64"])

    return call


def _args(path, mime=None):
    return argparse.Namespace(path=path, mime=mime)


def test_a_staged_file_arrives_whole(tmp_path):
    data = bytes(range(256)) * 300  # three chunks, the last one short
    path = tmp_path / "poster.jpg"
    path.write_bytes(data)
    staged = StagedMedia()
    out = stage(_args(path), _daemon(staged))
    assert out["mime"] == "image/jpeg" and out["size"] == len(data) > 2 * CHUNK_MAX
    taken, mime = staged.take(OWNER_CLIENT, out["upload"], "req_a")
    assert hashlib.sha256(taken).digest() == hashlib.sha256(data).digest() and mime == out["mime"]


def test_what_cannot_be_staged_is_refused(tmp_path):
    empty, unknown = tmp_path / "a.jpg", tmp_path / "noext"
    empty.touch()
    unknown.write_bytes(b"x")
    for args in (
        _args(empty),
        _args(unknown),
        _args(tmp_path / "gone.png"),
        _args(tmp_path, "a/b"),
    ):
        with pytest.raises(StageRefused):
            stage(args, _daemon(StagedMedia()))
    with pytest.raises(StageRefused, match="RATE_LIMITED"):
        stage(_args(unknown, "text/plain"), lambda _tool, _a: {"error": "RATE_LIMITED"})


def test_the_command_parses():
    args = build_parser().parse_args(["media", "stage", "a.png", "--mime", "image/png"])
    assert (args.verb, args.media_verb, str(args.path)) == ("media", "stage", "a.png")
