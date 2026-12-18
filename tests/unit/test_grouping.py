from datetime import timedelta

from receipt_flow.domain.models import DocumentKind
from receipt_flow.pipeline.classify import classify
from receipt_flow.pipeline.grouping import MessageGroup, group_messages
from tests.fixtures.pipeline import message

WINDOW = timedelta(minutes=5)


def ids(groups):
    return [g.message_ids for g in groups]


def test_text_after_photo_joins_it():
    groups = group_messages(
        [message(2, text="obra X", minutes=2), message(1, file_id="f", mime_type="image/jpeg")],
        WINDOW,
    )
    assert ids(groups) == [(1, 2)]
    assert groups[0].anchor.message_id == 1


def test_text_before_photo_joins_it():
    groups = group_messages(
        [
            message(1, text="a seguir", minutes=0),
            message(2, file_id="f", mime_type="image/jpeg", minutes=1),
        ],
        WINDOW,
    )
    assert ids(groups) == [(1, 2)]


def test_two_photos_are_never_merged():
    groups = group_messages(
        [
            message(1, file_id="a", mime_type="image/jpeg"),
            message(2, file_id="b", mime_type="image/jpeg", minutes=1),
        ],
        WINDOW,
    )
    assert ids(groups) == [(1,), (2,)]


def test_text_joins_the_nearest_photo():
    groups = group_messages(
        [
            message(1, file_id="a", mime_type="image/jpeg"),
            message(2, file_id="b", mime_type="image/jpeg", minutes=4),
            message(3, text="esta é da obra Y", minutes=5),
        ],
        WINDOW,
    )
    assert ids(groups) == [(1,), (2, 3)]


def test_texts_outside_window_split():
    groups = group_messages(
        [
            message(1, text="a", minutes=0),
            message(2, text="b", minutes=3),
            message(3, text="c", minutes=20),
        ],
        WINDOW,
    )
    assert ids(groups) == [(1, 2), (3,)]


def test_other_senders_and_replies_stay_apart():
    groups = group_messages(
        [
            message(1, file_id="a", mime_type="image/jpeg"),
            message(2, text="minha", minutes=1, sender=2),
            message(3, text="correção", minutes=1, reply_to=1),
        ],
        WINDOW,
    )
    assert ids(groups) == [(1,), (2,), (3,)]
    assert groups[2].reply_to == 1


def test_group_text_joins_captions():
    group = MessageGroup((message(1, text="a"), message(2, text=""), message(3, text="b")))
    assert group.text == "a\nb"
    assert group.file_message is None
    assert group.anchor.message_id == 1


def test_classify():
    assert (
        classify(MessageGroup((message(1, file_id="f", mime_type="application/pdf"),)))
        is DocumentKind.DOCUMENT
    )
    assert classify(MessageGroup((message(1, text="areia 20€"),))) is DocumentKind.PURCHASE_TEXT
    assert classify(MessageGroup((message(1, text="bom dia"),))) is DocumentKind.IRRELEVANT
    unsupported = message(1, file_id="f", mime_type="application/zip")
    assert classify(MessageGroup((unsupported,))) is DocumentKind.IRRELEVANT
