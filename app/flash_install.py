"""ACE Music v1 Flash from the page (v1.2, 22 Dec 2026): the same Install / Stop / Continue button as YuE2
(app/yue_install.py), with its own script (install\\install_flash.py), progress file and folder. The page shows ACE
Music's Community License and Acceptable Use Policy before this starts: that is one of the four conditions of their
permission (app/flash.py). When it is done the studio needs a restart: Flash's folder is read at start-up."""
import os

from . import flash, settings
from .settings import STUDIO
from .yue_install import YueInstall

SCRIPT = os.path.join(STUDIO, "install", "install_flash.py")
STATUS = os.path.join(STUDIO, "logs", "flash-install.json")  # not in the engine folder: see install_yue2.py
LICENSE = os.path.join(STUDIO, "install", "flash-license.txt")  # ACE Music's text, as on their Hugging Face page


class FlashInstall(YueInstall):
    name = "ACE Music v1 Flash"
    log_name = "install-flash.log"
    steps = 7

    @staticmethod
    def ready_file() -> str:
        return settings.ENGINE_FLASH_READY

    @staticmethod
    def is_available() -> bool:
        return flash.available()

    def __init__(self, script: str = SCRIPT, status: str = STATUS):
        super().__init__(script, status)


def license_text() -> str:
    try:
        with open(LICENSE, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""
