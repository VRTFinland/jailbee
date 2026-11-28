import pytest

from website.shots.fixture import FixtureError
from website.webshots.fixture import parse_web


def test_transcript_recording_and_cursor_steps():
    session = '12345678-1234-1234-1234-123456789abc'
    web = parse_web({'homes': [{'repo': 'demo', 'container': 'dev', 'session': session}], 'steps': [
        {'record_start': None}, {'send': None, 'cursor': False},
        {'reply': {'session': session, 'messages': [{'role': 'assistant', 'text': 'hello'}]}},
        {'record_stop': None},
    ]})
    assert web.homes[0]['session'] == session
    assert web.steps[1] == ('send', {})
    assert web.cursor == [True, False, True, True]


def test_cursor_must_be_boolean():
    with pytest.raises(FixtureError, match='cursor'):
        parse_web({'steps': [{'wait': 1, 'cursor': 'false'}]})
