from lim.core import system
from lim.image.acquire.transfer import decompress_command
from lim.image.plan import ImagePlan


def _fetching_tools(plan: ImagePlan) -> set[str]:
    if plan.signing_key_fingerprint is not None:
        return {"wget", "gpg"}
    missing = plan.download_url is not None and not plan.image_path.is_file()
    return {"wget"} if missing else set()


def require_for_the_old_system(plan: ImagePlan, *, encrypted: bool) -> None:
    system.require_tools(*_fetching_tools(plan), *(["cryptsetup"] if encrypted else []))


def require_for_the_new_system(plan: ImagePlan) -> None:
    is_archive = plan.distribution == "arch"
    unpacking = "bsdtar" if is_archive else decompress_command(plan.image_path)[0]
    tools = {unpacking} | _fetching_tools(plan)
    if plan.encrypt_system:
        tools.add("cryptsetup")
    if plan.formatted_by_lim:
        tools |= {"fdisk", "mkfs.vfat"}
        if plan.root_filesystem:
            tools.add(f"mkfs.{plan.root_filesystem}")
    system.require_tools(*tools)
