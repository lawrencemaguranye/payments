from pathlib import Path

from postilion_agent.trace import format_message, message_to_dict, parse_trace
from postilion_agent.trace.atm_message import dispensed_notes

FIXTURE = Path(__file__).parent / "fixtures" / "transaction_reply.trace"


def load() -> object:
    messages = parse_trace(FIXTURE.read_text())
    assert len(messages) == 1
    return messages[0]


def test_header_is_parsed():
    message = load()
    assert message.timestamp == "Aug 24 12h27:41.960"
    assert message.direction == "to"
    assert message.to_terminal
    assert message.terminal_id == "00090009"
    assert message.terminal_name == "Branch Lobby ATM"
    assert (message.host, message.port) == ("10.0.0.10", 64470)
    assert message.note == "online delivery"


def test_field_specs_are_decoded():
    message = load()
    message_class = message.field("message class")
    assert (message_class.value, message_class.data_type, message_class.length) == ("4", "n", 1)
    assert message_class.mandatory is True

    luno = message.field("LUNO")
    assert luno.value is None
    assert luno.is_set is False
    assert luno.mandatory is False
    assert luno.padding == "VAR:..0x1C"


def test_substituted_and_masked_values():
    message = load()
    next_state = message.field("next state id")
    assert next_state.value == "30"
    assert next_state.substituted is True
    assert next_state.is_masked is False

    screen_data = message.field("screen data")
    assert screen_data.is_masked is True
    assert screen_data.display_value == "<masked, 14 chars>"


def test_repeat_block():
    message = load()
    assert [r.name for r in message.repeats] == ["repeat print"]
    iterations = message.repeats[0].iterations
    assert len(iterations) == 1
    assert [f.name for f in iterations[0]] == ["printer flag", "printer data"]
    assert iterations[0][0].value == "0"
    assert iterations[0][1].value is None


def test_derived_observations():
    message = load()
    assert dispensed_notes(message) == 0
    summary = message_to_dict(message)["observations"]
    assert "no cash dispense requested (all cassette counts are zero)" in summary
    assert "nothing printed (every printer flag is 0)" in summary
    assert any("screen data" in line for line in summary)


def test_annotations_render_in_summary():
    text = format_message(load())
    assert "NDC Transaction Reply Command (message class 4)" in text
    assert "terminal moves to state 030" in text
    assert "do not retain - card returned to the customer" in text
    assert "TSN 0067" in text
    # 'function id' has no publicly sourced value table, so it must render bare.
    function_line = next(line for line in text.splitlines() if "function id" in line)
    assert function_line.split() == ["function", "id", "5"]


def test_unset_fields_hidden_by_default():
    message = load()
    assert "LUNO" not in format_message(message)
    assert "LUNO" in format_message(message, show_unset=True)


def test_multiple_messages_and_noise_lines():
    text = FIXTURE.read_text()
    combined = "some unrelated log line\n" + text + "\n" + text.replace("Message to", "Message from")
    messages = parse_trace(combined)
    assert len(messages) == 2
    assert [m.direction for m in messages] == ["to", "from"]
    # the message class table is direction-specific: only host -> terminal is mapped
    assert "Transaction Reply Command" in format_message(messages[0])
    assert "Transaction Reply Command" not in format_message(messages[1])


def test_json_shape():
    payload = message_to_dict(load())
    assert payload["message_class"] == "4"
    field_names = [f["name"] for f in payload["fields"]]
    assert field_names[0] == "message class"
    assert "retain card" in field_names
    assert payload["repeats"][0]["iterations"][0][0]["meaning"] == "do not print"
