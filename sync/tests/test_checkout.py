import subprocess

import pytest

from app.checkout import Checkout, CheckoutError


@pytest.fixture
def remote(tmp_path):
    path = tmp_path / "remote"
    def git(*a): subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
    def write(name, text):
        f = path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(text if isinstance(text, bytes) else text.encode())
    path.mkdir()
    git("init", "-b", "main")
    write("app.py", "".join(f"line {i}\n" for i in range(1, 41)))
    write("gone.py", "x\n")
    git("add", "."); git("commit", "-m", "base")
    git("checkout", "-b", "feature/x")
    write("app.py", "".join(f"line {i}\n" for i in range(1, 41)).replace("line 20\n", "line 20 changed\nextra\n"))
    write("src/naïve [1].py", "secret = 1\n")
    write("package-lock.json", "{}\n")
    write("logo.png", b"\x00\x01\x02")
    (path / "link").symlink_to("/etc/passwd")
    git("rm", "gone.py"); git("add", "."); git("commit", "-m", "change")
    git("checkout", "main")
    write("main_only.py", "later\n")
    git("add", "."); git("commit", "-m", "moved on")
    return path


@pytest.fixture
def co(remote, tmp_path):
    c = Checkout(tmp_path / "cache", remote.as_uri(), token="", key="r1")
    c.fetch("refs/heads/feature/x", "refs/heads/main")
    return c


def test_diff_is_against_the_common_base_and_knows_which_lines_can_be_commented(co):
    files = {f.path: f for f in co.changes()}
    assert set(files) == {"app.py", "gone.py", "src/naïve [1].py", "package-lock.json", "logo.png", "link"}  # not main_only.py
    app = files["app.py"]
    assert "+line 20 changed" in app.diff and {20, 21, 18, 23} <= app.lines and 1 not in app.lines and 40 not in app.lines
    assert files["src/naïve [1].py"].lines == {1}
    assert files["gone.py"].lines == set()


def test_binary_and_generated_files_are_listed_without_their_content(co):
    files = {f.path: f for f in co.changes()}
    assert files["logo.png"].diff is None and files["package-lock.json"].diff is None


def test_reading_listing_and_searching_the_changed_version(co):
    assert co.read("app.py", 20, 21) == "20: line 20 changed\n21: extra"
    assert "src/naïve [1].py" in co.list_files("") and co.list_files("src") == ["src/naïve [1].py"]
    assert co.search("extra") == ["app.py:21: extra"]
    assert co.search("no such text") == []


@pytest.mark.parametrize("path", ["../remote/app.py", "/etc/passwd", "nope.py", "-x", "src", "", "a\nb", ":(glob)**"])
def test_paths_outside_the_commit_do_not_exist(co, path):
    with pytest.raises(CheckoutError):
        co.read(path)


def test_a_link_shows_its_target_name_and_is_not_followed(co):
    assert co.read("link") == "1: /etc/passwd"


def test_searching_cannot_pass_options(co, tmp_path):
    assert co.search("--open-files-in-pager=touch /tmp/x") == []
    assert co.search("line 1", "--output=x") == []


def test_only_branches_can_be_fetched(remote, tmp_path):
    c = Checkout(tmp_path / "c2", remote.as_uri(), token="", key="r1")
    for bad in ("--upload-pack=touch /tmp/pwned", "main", "refs/heads/a b", "refs/heads/x:refs/heads/y", "refs/heads/../x"):
        with pytest.raises(CheckoutError):
            c.fetch(bad, "refs/heads/main")


def test_errors_never_contain_the_token(tmp_path):
    c = Checkout(tmp_path / "c3", "https://127.0.0.1:1/x", token="tok-secret", key="r1")
    with pytest.raises(CheckoutError) as e:
        c.fetch("refs/heads/a", "refs/heads/main")
    assert "tok-secret" not in str(e.value) and "dG9r" not in str(e.value)


def test_the_token_is_not_in_the_command_or_on_disk(remote, tmp_path, monkeypatch):
    seen = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda args, **k: seen.append(args) or real(args, **k))
    c = Checkout(tmp_path / "c4", remote.as_uri(), token="tok-secret", key="r1")
    c.fetch("refs/heads/feature/x", "refs/heads/main")
    assert "tok-secret" not in str(seen) and "OnRvay1zZWNyZXQ" not in str(seen)
    assert not [p for p in (tmp_path / "c4").rglob("*") if p.is_file() and b"secret" in p.read_bytes() and p.name == "config"]


def test_an_empty_search_is_refused(co):
    with pytest.raises(CheckoutError):
        co.search("  ")
