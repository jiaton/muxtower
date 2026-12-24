"""A picture's tag across the link: an older node sends none, and nothing but a tag gets into a header."""

from unittest.mock import Mock

import pytest

from muxtower.nodes.media import node_stat
from muxtower.sessions.etag import data_tag, names
from muxtower.sessions.media import MediaInfo
from muxtower.sessions.media_reading import MediaAsk

STAT = {"size": 3, "media_type": "image/png"}
TAG = data_tag(b"x")


@pytest.mark.parametrize(
    ("said", "tag"),
    [({}, None), ({"tag": None}, None), ({"tag": TAG}, TAG), ({"tag": 7}, None), ({"tag": f"{TAG}\r\nX: 1"}, None),
     ({"tag": f"{TAG}\n"}, None)],
)  # fmt: skip
def test_a_nodes_tag_is_taken_only_if_it_is_one(said: dict[str, object], tag: str | None) -> None:
    node = Mock(media_step=Mock(return_value={**STAT, **said}))
    assert node_stat(node, "mac~a1", MediaAsk(path="a.png")) == MediaInfo(3, "image/png", tag)


def test_a_tag_is_named_whole_or_not_at_all() -> None:
    assert names(f'"a", W/"{TAG}"', TAG)
    assert not names(None, TAG) and not names("", TAG) and not names(TAG, TAG) and not names(f'"{TAG[:-1]}"', TAG)
