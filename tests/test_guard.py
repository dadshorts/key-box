import hashlib
import json

from keybox.core import crypto, guard

KEY = "sk-test-FAKE-0123456789abcdefghij"
URL = "postgres://app:p4ss-FAKE-w0rd@db.example.test:5432/app?sslmode=require&x=1"
SPACED = "a FAKE pass phrase, with: punctuation"


def index_with(**values):
    index = guard.new_index()
    for name, value in values.items():
        guard.set_value(index, name, value)
    return index


def lookup(index):
    return crypto.b64d(index["salt"]), {h: n for n, h in index["hashes"].items()}


def test_index_holds_only_one_salted_full_value_hash_per_key():
    index = index_with(OPENAI_API_KEY=KEY, SUPABASE_DB_URL=URL)
    assert set(index) == {"format", "salt", "hashes"}
    assert set(index["hashes"]) == {"OPENAI_API_KEY", "SUPABASE_DB_URL"}  # one hash each, no more
    salt = crypto.b64d(index["salt"])
    assert len(salt) == 32
    assert index["hashes"]["OPENAI_API_KEY"] == hashlib.sha256(salt + KEY.encode()).hexdigest()
    text = json.dumps(index)
    assert KEY not in text and URL not in text


def test_no_hash_of_any_substring_is_in_the_index():
    """SME fix: piece hashes would let a key be rebuilt offline, piece by piece."""
    index = index_with(OPENAI_API_KEY=KEY, SUPABASE_DB_URL=URL)
    salt = crypto.b64d(index["salt"])
    stored = set(index["hashes"].values())
    for value in (KEY, URL):
        for start in range(len(value)):
            for end in range(start + 1, len(value) + 1):
                piece = value[start:end]
                if piece != value:
                    assert guard.value_hash(salt, piece) not in stored
        # nor is the unsalted hash of the value
        assert hashlib.sha256(value.encode()).hexdigest() not in stored


def test_salt_makes_two_boxes_differ():
    a, b = index_with(A_KEY=KEY), index_with(A_KEY=KEY)
    assert a["salt"] != b["salt"] and a["hashes"]["A_KEY"] != b["hashes"]["A_KEY"]


def test_values_under_8_characters_are_not_indexed():
    index = index_with(SHORT_ONE="1234567", OK_ONE="sk-test-FAKE-0123456789abcdef")
    assert set(index["hashes"]) == {"OK_ONE"}
    guard.set_value(index, "OK_ONE", "short")  # replaced by a short value: hash removed
    assert index["hashes"] == {}


def test_spec_delimiters_cut_tokens():
    line = "a b\t'c'\"d\"e=f:g,h;i/j?k&l@m"
    tokens = [m.group(0) for m in guard._TOKEN.finditer(line)]
    assert tokens == list("abcdefghijklm")


def test_finds_a_plain_token_in_common_shapes():
    index = index_with(OPENAI_API_KEY=KEY)
    salt, by_hash = lookup(index)
    for line in (
        f"OPENAI_API_KEY={KEY}",
        f'api_key = "{KEY}"',
        f"const k = '{KEY}';",
        f"  key: {KEY}",
        f"curl -H 'Authorization: Bearer {KEY}' https://api.example.test",
        f"https://api.example.test/v1?key={KEY}&x=1",
        f"client = OpenAI(api_key=`{KEY}`)",
        f"send({KEY})",
        f"[{KEY}]",
        f"<{KEY}>",
    ):
        assert guard.find_in_line(salt, by_hash, line) == "OPENAI_API_KEY", line


def test_finds_values_that_contain_delimiters():
    """A database URL or a phrase with spaces only matches as a run of tokens."""
    index = index_with(SUPABASE_DB_URL=URL, ADMIN_PASS_PHRASE=SPACED)
    salt, by_hash = lookup(index)
    assert guard.find_in_line(salt, by_hash, f'DATABASE_URL="{URL}"') == "SUPABASE_DB_URL"
    assert guard.find_in_line(salt, by_hash, f"url: {URL}  # prod") == "SUPABASE_DB_URL"
    assert guard.find_in_line(salt, by_hash, f"pw = '{SPACED}'") == "ADMIN_PASS_PHRASE"


def test_no_false_alarm_on_near_misses():
    index = index_with(OPENAI_API_KEY=KEY)
    salt, by_hash = lookup(index)
    for line in (KEY[:-1], KEY + "x", KEY.upper(), "OPENAI_API_KEY=keybox:OPENAI_API_KEY", ""):
        assert guard.find_in_line(salt, by_hash, line) is None


DIFF = """diff --git a/src/config.js b/src/config.js
index 1111111..2222222 100644
--- a/src/config.js
+++ b/src/config.js
@@ -3,0 +4,2 @@ const a = 1;
+const safe = "nothing to see";
+const key = "{key}";
@@ -20 +22 @@
-old line with {key}
+new harmless line
diff --git a/notes with space.md b/notes with space.md
new file mode 100644
--- /dev/null
+++ b/notes with space.md\t
@@ -0,0 +1,3 @@
+# notes
+++ b/not-a-header.txt
+db is {url}
\\ No newline at end of file
"""


def test_scan_diff_reports_file_and_line_and_never_the_value():
    index = index_with(OPENAI_API_KEY=KEY, SUPABASE_DB_URL=URL)
    findings = guard.scan_diff(index, DIFF.format(key=KEY, url=URL))
    assert findings == [
        guard.Finding("src/config.js", 5, "OPENAI_API_KEY"),
        guard.Finding("notes with space.md", 3, "SUPABASE_DB_URL"),
    ]
    assert KEY not in repr(findings) and URL not in repr(findings)


def test_removed_lines_do_not_block():
    index = index_with(OPENAI_API_KEY=KEY)
    diff = "+++ b/a.txt\n@@ -1 +0,0 @@\n-token {key}\n".format(key=KEY)
    assert guard.scan_diff(index, diff) == []


def test_added_line_that_looks_like_a_header_is_still_scanned():
    index = index_with(OPENAI_API_KEY=KEY)
    diff = f"+++ b/a.txt\n@@ -0,0 +1,2 @@\n+++ b/fake {KEY}\n+plain\n"
    assert guard.scan_diff(index, diff) == [guard.Finding("a.txt", 1, "OPENAI_API_KEY")]


def test_empty_index_scans_nothing():
    assert guard.scan_diff(guard.new_index(), DIFF.format(key=KEY, url=URL)) == []


def test_long_minified_line_is_handled():
    index = index_with(OPENAI_API_KEY=KEY)
    salt, by_hash = lookup(index)
    line = ";".join(f"v{i}=f({i})" for i in range(5000)) + f';k="{KEY}"'
    assert guard.find_in_line(salt, by_hash, line) == "OPENAI_API_KEY"


def test_finds_values_that_start_or_end_with_a_delimiter():
    """Base64 keys end in `=`; generated passwords can start or end with punctuation."""
    padded = "c2stdGVzdC1GQUtFLWFiY2RlZmdoaWo="
    double = "QUJDREVGR0hJSktMTU5PUFFSU1RVVg=="
    slashy = "/FAKE/secret/with/slashes/"
    punct = "@FAKE-pass-word-9;"
    index = index_with(PADDED_KEY=padded, DOUBLE_KEY=double, SLASHY_KEY=slashy, PUNCT_PASS=punct)
    salt, by_hash = lookup(index)
    assert guard.find_in_line(salt, by_hash, f"AWS_SECRET={padded}") == "PADDED_KEY"
    assert guard.find_in_line(salt, by_hash, f'secret: "{double}",') == "DOUBLE_KEY"
    assert guard.find_in_line(salt, by_hash, f"path = '{slashy}'") == "SLASHY_KEY"
    assert guard.find_in_line(salt, by_hash, f"pw={punct}") == "PUNCT_PASS"
    assert guard.find_in_line(salt, by_hash, f"pw = {punct} # note") == "PUNCT_PASS"
    # and still exact: one character short is not a match
    assert guard.find_in_line(salt, by_hash, f"AWS_SECRET={padded[:-1]}") is None


def test_candidates_never_reach_across_whitespace_at_the_edges():
    found = set(guard.candidates("aaaaaaaa == bbbbbbbb"))
    assert "aaaaaaaa" in found and "bbbbbbbb" in found and "aaaaaaaa == bbbbbbbb" in found
    assert not any(c.startswith(" ") or c.endswith(" ") for c in found)


def test_long_lines_get_a_lighter_search_that_still_finds_plain_and_url_values():
    import time

    index = index_with(OPENAI_API_KEY=KEY, SUPABASE_DB_URL=URL)
    salt, by_hash = lookup(index)
    filler = ";".join(f"v{i}=f({i})" for i in range(20000))  # about 250 KB on one line
    started = time.perf_counter()
    assert guard.find_in_line(salt, by_hash, filler) is None
    assert time.perf_counter() - started < 5  # stays usable as a commit hook
    assert guard.find_in_line(salt, by_hash, filler + f';k="{KEY}"') == "OPENAI_API_KEY"
    # Known limit, stated in SECURITY.md: on a very long line a value made of
    # more than 8 pieces (this URL has 10) is not found.
    assert guard.find_in_line(salt, by_hash, f'u="{URL}";' + filler) is None
    assert guard.find_in_line(salt, by_hash, f'u="{URL}";') == "SUPABASE_DB_URL"  # normal line: found
    short_url = "https://u:FAKEq8Zr2LxV7nTe4@h.test/db"  # 5 pieces: within the lighter search
    index = index_with(SHORT_DB_URL=short_url)
    salt, by_hash = lookup(index)
    assert guard.find_in_line(salt, by_hash, filler + f';u="{short_url}"') == "SHORT_DB_URL"
