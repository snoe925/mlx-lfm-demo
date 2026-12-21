import mlx_lfm_demo.lfm_chat as lfm_chat_module
from mlx_lfm_demo.lfm_chat import LfmChat, TOOL_RESULT_NUDGE


def test_execute_tool_calls_accepts_minicpm_function_call(monkeypatch):
    raw_tool_call = (
        "<think>write then run</think>\n"
        '<function name="write_file">'
        '<param name="file_path">./share/tmp/date_script.sh</param>'
        '<param name="content"><![CDATA[#!/bin/bash\ndate]]></param>'
        "</function>"
    )
    seen = {}

    def fake_tool_call(content):
        seen["content"] = content
        return '"SUCCESS"'

    monkeypatch.setattr(lfm_chat_module, "tool_call", fake_tool_call)

    chat = LfmChat.__new__(LfmChat)
    messages = [{"role": "assistant", "content": raw_tool_call}]

    updated = chat.execute_tool_calls(messages)

    assert seen["content"] == raw_tool_call
    assert updated[0]["tool_executed"] is True
    assert updated[-1] == {
        "role": "tool",
        "content": f'"SUCCESS"{TOOL_RESULT_NUDGE}',
    }


def test_execute_tool_calls_accepts_lfm3_xml_tool_call(monkeypatch):
    raw_tool_call = (
        "<tool_call>\n"
        "<function=write_file>\n"
        "<parameter=file_path>\n"
        "./share/tmp/date_script.sh\n"
        "</parameter>\n"
        "<parameter=content>\n"
        "#!/bin/bash\n"
        "date\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    seen = {}

    def fake_tool_call(content):
        seen["content"] = content
        return '"SUCCESS"'

    monkeypatch.setattr(lfm_chat_module, "tool_call", fake_tool_call)

    chat = LfmChat.__new__(LfmChat)
    messages = [{"role": "assistant", "content": raw_tool_call}]

    updated = chat.execute_tool_calls(messages)

    assert seen["content"] == raw_tool_call
    assert updated[0]["tool_executed"] is True
    assert updated[-1] == {
        "role": "tool",
        "content": f'"SUCCESS"{TOOL_RESULT_NUDGE}',
    }


def test_execute_tool_call_passes_through_xml_payload(monkeypatch):
    raw_tool_call = (
        "<tool_call>\n"
        "<function=linux>\n"
        "<parameter=script_file_name>\n"
        "./share/tmp/date_script.sh\n"
        "</parameter>\n"
        "<parameter=action>\n"
        "run\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )

    def fake_tool_call(content):
        assert content == raw_tool_call
        return '{"exit_code":0}'

    monkeypatch.setattr(lfm_chat_module, "tool_call", fake_tool_call)

    chat = LfmChat.__new__(LfmChat)
    result = chat.execute_tool_call(raw_tool_call)

    assert result == {"role": "tool", "content": '{"exit_code":0}'}
