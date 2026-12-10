"""Output boundaries are recognized across arbitrary pipe reads."""

from jailbee.dashboard.member_progress import MemberEvent, MemberStream


def test_member_stream_handles_split_frames_and_keeps_unrecognized_bytes():
    output: list[str] = []
    events: list[MemberEvent] = []
    stream = MemberStream("private", ("one", "two"), output.append, events.append)
    unknown = "\x00jb-member:other:start:two\x00"
    wire = (
        "plan\x00jb-member:private:start:one\x00"
        + unknown
        + "first\x00jb-member:private:done:one\x00"
        "\x00jb-member:private:start:two\x00second"
    )
    for char in wire:
        stream.feed(char)
    stream.feed("", final=True)
    assert "".join(output) == "plan" + unknown + "firstsecond"
    assert [event for event in events if event.state] == [
        MemberEvent("one", "running"),
        MemberEvent("one", "done"),
        MemberEvent("two", "running"),
        MemberEvent("two", "failed"),
    ]
    assert "".join(event.output for event in events if event.name == "one") == unknown + "first"
    assert "".join(event.output for event in events if event.name == "two") == "second"


def test_member_stream_waits_for_invocation_result_after_multiple_output_spans():
    output: list[str] = []
    events: list[MemberEvent] = []
    stream = MemberStream("private", ("one", "two"), output.append, events.append)
    prefix = "\x00jb-member:private:"
    stream.feed(f"{prefix}start:one\x00first target{prefix}pause:one\x00summary")
    assert [event for event in events if event.state] == [MemberEvent("one", "running")]
    stream.feed(f"{prefix}start:one\x00second target{prefix}pause:one\x00")
    stream.feed(f"{prefix}result-failed:one\x00", final=True)
    assert [event for event in events if event.state] == [
        MemberEvent("one", "running"),
        MemberEvent("one", "failed"),
    ]
    assert "".join(event.output for event in events) == "first targetsecond target"
    assert "".join(output) == "first targetsummarysecond target"


def test_private_unknown_frames_are_suppressed_even_when_split():
    output = []
    events = []
    stream = MemberStream("private", ("one",), output.append, events.append)
    wire = "before\x00jb-member:private:future:other\x00after\x00jb-member:foreign:start:one\x00end"
    for char in wire:
        stream.feed(char)
    stream.feed("", final=True)
    assert "".join(output) == "beforeafter\x00jb-member:foreign:start:one\x00end"
    assert events == []


def test_incomplete_and_oversized_private_frames_do_not_leak():
    output = []
    stream = MemberStream("private", ("one",), output.append, lambda _: None)
    stream.feed("before\x00jb-member:private:" + "x" * 100000)
    assert len(stream._pending) < 4096
    stream.feed("more\x00after\x00jb-member:private:unfinished", final=True)
    assert "".join(output) == "beforeafter"
