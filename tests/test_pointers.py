import pytest

from keybox import errors
from keybox.core import pointers

SAMPLE = (
    "# settings\n"
    "OPENAI_API_KEY=keybox:OPENAI_API_KEY\n"
    "DATABASE_URL=\"keybox:SUPABASE_DB_URL\"\n"
    "HELPER_IN_DEVICE=2\n"
    "export GREETING='hello there'  # a comment\n"
    "\n"
    "EMPTY=\n"
)


def test_find_pointers_maps_env_names_to_key_names():
    assert pointers.find_pointers(SAMPLE) == {
        "OPENAI_API_KEY": "OPENAI_API_KEY",
        "DATABASE_URL": "SUPABASE_DB_URL",
    }


def test_non_secret_lines_are_not_pointers():
    assert "HELPER_IN_DEVICE" not in pointers.find_pointers(SAMPLE)


def test_bad_pointer_name_is_exit_code_6():
    with pytest.raises(errors.KeyboxError) as info:
        pointers.find_pointers("X=keybox:openai key\n")
    assert info.value.code == errors.EXIT_BAD_NAME


def test_values_are_decoded_like_a_dotenv_loader():
    text = (
        'A="two\\nlines and a \\"quote\\""\n'
        "B='single $literal \\n'\n"
        "C=plain value   # trailing comment\n"
        "D = spaced\n"
        "export E=exported\n"
        'F="multi\nline"\n'
        "G=has#hash\n"
    )
    values = {p.name: p.value for p in pointers.parse(text)}
    assert values == {
        "A": 'two\nlines and a "quote"',
        "B": "single $literal \\n",
        "C": "plain value",
        "D": "spaced",
        "E": "exported",
        "F": "multi\nline",
        "G": "has#hash",
    }


def test_line_numbers():
    text = '# c\nA=1\nB="x\ny"\nC=3\n'
    assert [(p.name, p.line_no) for p in pointers.parse(text)] == [("A", 2), ("B", 3), ("C", 5)]


def test_unterminated_quote_is_left_alone():
    text = 'A="never closed\nB=2\n'
    assert [p.name for p in pointers.parse(text)] == ["B"]


def test_rewrite_changes_only_the_chosen_values():
    text = (
        "# keep me\r\n"
        'export OPENAI_API_KEY="sk-test-FAKE-123456"  # main\r\n'
        "HELPER_IN_DEVICE=2\r\n"
        "TOKEN=abc123FAKE\r\n"
    )
    pairs = {p.name: p for p in pointers.parse(text)}
    out = pointers.rewrite(
        text,
        {pairs["OPENAI_API_KEY"].start: "OPENAI_API_KEY", pairs["TOKEN"].start: "TRAVEL_TOKEN"},
    )
    assert out == (
        "# keep me\r\n"
        "export OPENAI_API_KEY=keybox:OPENAI_API_KEY  # main\r\n"
        "HELPER_IN_DEVICE=2\r\n"
        "TOKEN=keybox:TRAVEL_TOKEN\r\n"
    )
    assert "sk-test-FAKE" not in out
    assert pointers.find_pointers(out) == {
        "OPENAI_API_KEY": "OPENAI_API_KEY",
        "TOKEN": "TRAVEL_TOKEN",
    }


def test_rewrite_handles_a_multi_line_value():
    text = 'PEM="-----BEGIN FAKE-----\nabc\n-----END FAKE-----"\nNEXT=1\n'
    pair = pointers.parse(text)[0]
    assert pointers.rewrite(text, {pair.start: "FAKE_PEM_KEY"}) == "PEM=keybox:FAKE_PEM_KEY\nNEXT=1\n"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_read_text_handles_windows_encodings(tmp_path, encoding):
    path = tmp_path / ".env"
    path.write_bytes("A_B=caf\u00e9\n".encode(encoding))
    text, found = pointers.read_text(path)
    assert text == "A_B=caf\u00e9\n" and found == encoding
    assert text.encode(found) == path.read_bytes()


def test_binary_file_is_a_clear_error(tmp_path):
    path = tmp_path / ".env"
    path.write_bytes(b"\x80\x81\x82")
    with pytest.raises(errors.KeyboxError):
        pointers.read_text(path)
