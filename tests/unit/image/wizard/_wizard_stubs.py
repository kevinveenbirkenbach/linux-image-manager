from lim.core.device import Device
from lim.image import wizard


def stub_image_steps(monkeypatch, choose_image, user_entry):
    monkeypatch.setattr(wizard, "_intro", lambda: None)
    monkeypatch.setattr(wizard.choosers, "choose_linux_image", choose_image)
    monkeypatch.setattr(wizard.verify, "confirm_unverified", lambda _plan: None)
    monkeypatch.setattr(wizard.crossarch, "ensure_ready", lambda _architecture: None)
    monkeypatch.setattr(wizard.tools, "require_for_the_new_system", lambda _plan: None)
    monkeypatch.setattr(wizard, "_select_target", lambda: Device("sda"))
    monkeypatch.setattr(wizard.cache, "prepare_image_folder", lambda _plan: "kevin")
    monkeypatch.setattr(wizard.pwd, "getpwnam", lambda _user: user_entry)
