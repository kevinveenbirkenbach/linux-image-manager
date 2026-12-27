import pytest

from tests.unit.image.initramfs.files._open_image import (
    CLOSED_FSTAB,
    CONF,
    FSTAB,
    advised,
    report,
    update,
)

pytestmark = pytest.mark.usefixtures("home", "fake_runner")


@pytest.fixture
def conf(old_image):
    _backend, session, image = old_image
    root = session.root_mount_path
    (root / FSTAB).write_text(CLOSED_FSTAB)
    image.chmod(0o600)
    return root / CONF


@pytest.mark.parametrize(
    "text",
    [
        "UMASK=0077 # keys\n",
        "MODULES=most\nUMASK=0077\t# don't open UMASK\n",
        "UMASK=0077\nMODULES=most # and no other UMASK=0022\n",
        "UMASK=0077\nCOMPRESS=\"zstd -1\" # UMASK stands above\nA='b c'  #UMASK",
        "UMASK=0077\n  # UMASK=0022\nRESUME=x#y # UMASK\n",
    ],
)
def test_a_comment_does_not_open_a_closed_file(old_image, conf, capsys, text):
    backend, session, _image = old_image
    conf.write_text(text)
    assert report(backend, session) is True
    update(backend, session)
    assert conf.read_text() == text
    assert not advised(capsys)


@pytest.mark.parametrize(
    "text",
    [
        "UMASK=0022 # UMASK=0077\n",
        "UMASK=0077# keys\n",
        "UMASK=0077\nA=b# UMASK=0022\n",
        "UMASK=0077\nA='b # c' UMASK=0022\n",
        'UMASK=0077\nA="b # c" UMASK=0022\n',
        "UMASK=0077\nA=${B:- # } UMASK=0022\n",
        "UMASK=0077\nA=b\\ # UMASK=0022\n",
        "A=b\x0cUMASK=0077\n",
        "UMASK=0022\\\nUMASK=0077 # keys\n",
        "UMASK=0022\nA='b\nUMASK=0077 # keys\n'\n",
    ],
)
def test_what_only_looks_like_a_comment_or_a_setting_is_closed_again(old_image, conf, text):
    backend, session, _image = old_image
    conf.write_text(text)
    assert report(backend, session) is False
    update(backend, session)
    assert conf.read_text() == f"{text}UMASK=0077\n"
