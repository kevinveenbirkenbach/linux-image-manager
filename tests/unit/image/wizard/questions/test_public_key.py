import base64

import pytest

from lim.image import raspberry
from lim.image.acquire import questions
from lim.image.plan import ImagePlan
from tests._keys import PUBLIC_KEY, PUBLIC_KEYS

STICKS = ("stick/ed25519.pub", "stick/p256.pub")
LAST_BYTE_OF_THE_POINT = {
    "p256.pub": -1,
    "p384.pub": -1,
    "p521.pub": -1,
    "stick/p256.pub": -1 - len(b"\0\0\0\4ssh:"),
}


@pytest.fixture
def good(home):
    path = home / "good.pub"
    path.write_text(PUBLIC_KEY)
    return path


def _with_a_damaged_point(name):
    kind, encoded, comment = (PUBLIC_KEYS / name).read_text().split()
    blob = bytearray(base64.b64decode(encoded))
    blob[LAST_BYTE_OF_THE_POINT[name]] ^= 1
    return f"{kind} {base64.b64encode(blob).decode()} {comment}\n"


def _with_another_mark(point):
    return b"\5" + point[1:]


def _with_x_past_the_prime(point):
    x = int.from_bytes(point[1:67], "big") + 2**521 - 1
    return point[:1] + x.to_bytes(66, "big") + point[67:]


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("path", sorted(PUBLIC_KEYS.rglob("*.pub")), ids=lambda path: path.stem)
def test_a_real_key_of_every_kind_is_taken(answers, path):
    answers(str(path))
    assert questions.ask_public_key("key", required=True) == path


@pytest.mark.parametrize("name", LAST_BYTE_OF_THE_POINT)
def test_a_key_with_a_damaged_point_is_asked_again(good, answers, name):
    damaged = good.with_name("damaged.pub")
    damaged.write_text(_with_a_damaged_point(name))
    answers(str(damaged), str(good))
    assert questions.ask_public_key("key", required=True) == good


@pytest.mark.parametrize("change", [_with_another_mark, _with_x_past_the_prime])
def test_a_point_that_fits_the_curve_but_is_written_wrong_is_asked_again(good, answers, change):
    kind, encoded, comment = (PUBLIC_KEYS / "p521.pub").read_text().split()
    blob = base64.b64decode(encoded)
    changed = base64.b64encode(blob[:-133] + change(blob[-133:])).decode()
    wrong = good.with_name("wrong.pub")
    wrong.write_text(f"{kind} {changed} {comment}\n")
    answers(str(wrong), str(good))
    assert questions.ask_public_key("key", required=True) == good


@pytest.mark.parametrize(
    "options",
    [
        'permitopen="bad"',
        'permitopen="pi.lan:65536"',
        'permitopen="pi.lan:0065536"',
        'permitopen="pi.lan:http"',
        'permitlisten="0"',
        'command="date",command="uptime"',
        'from="10.0.0.0/8",FROM="10.0.0.0/8"',
        'from=""',
        'from="10.0.0.1/8"',
        'from="10.0.0.0/255.0.0.0"',
        'from="10.0.0.0/8, 192.168.0.0/16"',
        'from="!10.0.0.0/8"',
        'from="192.168.1"',
        'from="192.168.1."',
        'from="192.168.1?"',
        'from="laptop.lan"',
    ],
)
def test_an_option_that_keeps_everybody_out_is_asked_again(good, answers, options):
    wrong = good.with_name("wrong.pub")
    wrong.write_text(f"{options} {PUBLIC_KEY}")
    answers(str(wrong), str(good))
    assert questions.ask_public_key("key", required=True) == good


@pytest.mark.parametrize(
    "options",
    [
        'permitopen="pi.lan:80",permitopen="[::1]:*"',
        'permitopen="pi.lan:000080"',
        'permitlisten="8080",permitlisten="localhost:8081"',
        'command="ssh -o from=\\"x\\" pi",no-pty',
        'from="10.0.0.0/8,!10.1.0.0/16,fe80::/10,192.168.1.*,laptop.lan"',
        'from="192.168.1.1?"',
        'from="2001:db8::1"',
        'from="2001:db8:*"',
    ],
)
def test_an_option_with_a_right_value_is_taken(good, answers, options):
    good.write_text(f"{options} {PUBLIC_KEY}")
    answers(str(good))
    assert questions.ask_public_key("key", required=True) == good


@pytest.mark.parametrize("name", STICKS)
@pytest.mark.parametrize(("distribution", "asked"), [("retropie", 2), ("raspios", 1)])
def test_the_key_of_a_security_stick_is_asked_again_where_ssh_is_too_old(
    good, answers, name, distribution, asked
):
    stick = PUBLIC_KEYS / name
    paths = [str(stick), str(good)][:asked]
    case = ["n"] if distribution == "retropie" else []
    answers(*paths, "n", "n", "", "pi", "n", *case)
    given = raspberry.ask_about_the_system(ImagePlan(distribution=distribution), written=True)
    assert given.public_key_path == paths[-1]


def _asked_on_retropie(answers, *paths):
    answers(*map(str, paths), "n", "n", "", "pi", "n", "n")
    given = raspberry.ask_about_the_system(ImagePlan(distribution="retropie"), written=True)
    return given.public_key_path


@pytest.mark.parametrize("option", ["no-touch-required", "verify-required"])
def test_retropie_asks_again_for_an_option_its_ssh_server_does_not_know(
    good, answers, capsys, option
):
    newer = good.with_name("newer.pub")
    newer.write_text(f"no-pty,{option.title()} {PUBLIC_KEY}")
    assert _asked_on_retropie(answers, newer, good) == str(good)
    told = capsys.readouterr().out
    assert f"{newer} holds the option {option}. The SSH server of retropie" in told


def test_retropie_names_everything_its_ssh_server_does_not_know(good, answers, capsys):
    newer = good.with_name("newer.pub")
    newer.write_text(f"verify-required {(PUBLIC_KEYS / STICKS[0]).read_text()}")
    assert _asked_on_retropie(answers, newer, good) == str(good)
    told = capsys.readouterr().out
    assert "holds the key of a security stick and the option verify-required" in told


@pytest.mark.parametrize(
    "text",
    [
        f"verify-required {PUBLIC_KEY}{PUBLIC_KEY}",
        f'command="echo no-touch-required,verify-required",no-pty {PUBLIC_KEY}',
    ],
    ids=["another line works", "only inside a command"],
)
def test_retropie_takes_a_key_that_its_ssh_server_lets_in(good, answers, text):
    good.write_text(text)
    assert _asked_on_retropie(answers, good) == str(good)


@pytest.mark.parametrize(
    ("value", "named"),
    [
        ("10.0.0.0/8, 192.168.0.0/16", True),
        ("10.0.0.0/8 ,192.168.0.0/16", True),
        ("10.0.0.0/8 192.168.0.0/16", False),
        ("192.168.1", False),
    ],
)
def test_a_space_in_a_from_that_is_fine_without_it_is_named(good, answers, capsys, value, named):
    wrong = good.with_name("wrong.pub")
    wrong.write_text(f'no-pty,from="{value}" {PUBLIC_KEY}')
    answers(str(wrong), str(good))
    assert questions.ask_public_key("key", required=True) == good
    assert ("holds a space" in capsys.readouterr().out) == named
