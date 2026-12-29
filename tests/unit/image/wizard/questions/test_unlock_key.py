import pytest

from lim.image import raspberry
from lim.image.acquire import questions
from lim.image.plan import ImagePlan
from tests._keys import PUBLIC_KEY

ONLY_LATER = 'from="10.0.0.0/8"'


@pytest.fixture
def good(home):
    path = home / "good.pub"
    path.write_text(PUBLIC_KEY)
    return path


@pytest.fixture
def only_later(good):
    path = good.with_name("only-later.pub")
    path.write_text(f"{ONLY_LATER} {PUBLIC_KEY}")
    return path


@pytest.mark.parametrize(
    "line",
    [
        f"{ONLY_LATER} {PUBLIC_KEY}",
        f"{ONLY_LATER},restrict {PUBLIC_KEY}",
        f"restrict,pty {PUBLIC_KEY}",
        f"no-user-rc {PUBLIC_KEY}",
        f"port-forwarding {PUBLIC_KEY}",
        f'permitlisten="8080" {PUBLIC_KEY}',
        f'permitopen="pi.lan/80" {PUBLIC_KEY}',
        f'permitopen=":80" {PUBLIC_KEY}',
        f" {PUBLIC_KEY}",
        f"restrict  {PUBLIC_KEY}",
        f"restrict \t{PUBLIC_KEY}",
        PUBLIC_KEY.replace(" ", "  ", 1),
        PUBLIC_KEY.replace(" ", "\t"),
        PUBLIC_KEY.replace("\n", "\0\n"),
        f"{PUBLIC_KEY.strip()}{'x' * 4200}\n",
    ],
)
def test_a_line_that_dropbear_refuses_is_asked_again(good, answers, line):
    wrong = good.with_name("wrong.pub")
    wrong.write_text(line)
    answers(str(wrong), str(good))
    assert questions.ask_unlock_key("key") == good


def test_a_command_that_would_run_instead_of_the_unlock_is_asked_again(good, answers):
    wrong = good.with_name("wrong.pub")
    wrong.write_text(f'command="uptime" {PUBLIC_KEY}')
    answers(str(wrong), str(good))
    assert questions.ask_unlock_key("key") == good


@pytest.mark.parametrize(
    "line",
    [
        f"restrict {PUBLIC_KEY}",
        f"No-Pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding {PUBLIC_KEY}",
        f'permitopen="pi.lan:80",permitopen="[::1]:*" {PUBLIC_KEY}',
        f"# my laptop\n\n{PUBLIC_KEY}",
        PUBLIC_KEY.replace("\n", "\r\n"),
        PUBLIC_KEY.replace("lim-e2e", "J\u00fcrgen  on two laptops").strip(),
    ],
)
def test_a_line_that_dropbear_takes_is_no_reason_to_ask_again(good, answers, line):
    good.write_text(line)
    answers(str(good))
    assert questions.ask_unlock_key("key") == good


def test_one_key_that_dropbear_takes_is_enough(only_later, answers):
    only_later.write_text(f"{ONLY_LATER} {PUBLIC_KEY}{PUBLIC_KEY}")
    answers(str(only_later))
    assert questions.ask_unlock_key("key") == only_later


@pytest.mark.parametrize("encrypted", [True, False])
def test_image_asks_for_another_key_only_when_the_disk_is_encrypted(
    good, only_later, answers, encrypted
):
    paths = [str(only_later), str(good)] if encrypted else [str(only_later)]
    answers(*paths, "n", "n", "", "pi", "n")
    plan = ImagePlan(distribution="arch", encrypt_system=encrypted)
    given = raspberry.ask_about_the_system(plan, written=True)
    assert given.public_key_path == paths[-1]
