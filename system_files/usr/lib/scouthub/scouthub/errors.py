"""Explain common error messages in plain English, with a next step."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Explanation:
    pattern: str
    meaning: str
    next_step: str


CATALOG = [
    Explanation(r"read-only file system",
                "SCOUTHUB's system files can't be changed directly. This keeps the system safe and "
                "makes every update reversible.",
                "Install apps from the Software app (Flatpak). For command-line tools, use a toolbox: "
                "run `toolbox create` then `toolbox enter`."),
    Explanation(r"(dnf|yum|apt(-get)?): command not found|cannot install.*rpm-ostree",
                "SCOUTHUB doesn't install programs into the system the way some Linux systems do.",
                "Use the Software app, or `flatpak install <app>`. Developers can use `toolbox enter`."),
    Explanation(r"permission denied|operation not permitted|eacces",
                "The program isn't allowed to use that file or device.",
                "Check the file belongs to you. For apps, grant access with a Permission Lease in Apps."),
    Explanation(r"no space left on device|enospc|disk (is )?full",
                "The disk is full, so nothing new can be saved.",
                "Open Tools, Free up space, to see what can be removed safely."),
    Explanation(r"could not resolve host|name or service not known|temporary failure in name resolution|dns_probe",
                "The PC couldn't find the address of a website or server (a DNS problem).",
                "Run Diagnostics, Check my network."),
    Explanation(r"network is unreachable|no route to host",
                "The PC isn't connected to a network that leads to the destination.",
                "Run Diagnostics, Check my network."),
    Explanation(r"connection refused",
                "The other computer is reachable but nothing is accepting connections on that port.",
                "The service may be stopped, or the address or port number is wrong."),
    Explanation(r"connection timed out|timed out",
                "The other side didn't answer in time.",
                "Check your network, then try again. A firewall may be blocking it."),
    Explanation(r"certificate verify failed|ssl.*certificate|sec_error|net::err_cert",
                "The website's security certificate couldn't be verified. This can mean the PC clock is "
                "wrong, or someone is intercepting the connection.",
                "Check the date and time are correct. Don't enter passwords on that site until fixed."),
    Explanation(r"command not found",
                "The command isn't installed or is misspelled.",
                "Check the spelling. Command-line tools can be installed inside a toolbox."),
    Explanation(r"no such file or directory|enoent",
                "The file or folder named doesn't exist at that location.",
                "Check the name and folder. If it was deleted recently, use Rewind to get it back."),
    Explanation(r"segmentation fault|core dumped|sigsegv",
                "The program crashed because of a bug in it.",
                "Restart the app. If it started after an update, roll the app back in Rewind."),
    Explanation(r"\bkilled\b|out of memory|oom",
                "The PC ran out of memory, so the system stopped a program to stay responsive.",
                "Close apps you aren't using, or set a memory limit for heavy apps in Apps."),
    Explanation(r"input/output error|\beio\b|i/o error",
                "The disk or USB device reported a read or write failure. The device may be failing.",
                "Copy important files elsewhere now, then run Diagnostics."),
    Explanation(r"device or resource busy|ebusy",
                "Another program is using that file or device.",
                "Close other apps using it and try again. For USB drives, close file windows first."),
    Explanation(r"error while loading shared libraries",
                "The program needs a library that isn't available in this environment.",
                "Install the app as a Flatpak, which brings its own libraries."),
    Explanation(r"authentication fail|incorrect password|access denied|401|403 forbidden",
                "The login details were not accepted, or the account isn't allowed in.",
                "Check the username and password. For websites, try signing in again."),
    Explanation(r"\b404\b|not found",
                "The page or file you asked for doesn't exist on the server.",
                "Check the address for typos, or search the site for the page."),
    Explanation(r"exec format error|wrong architecture",
                "The program was built for a different type of processor.",
                "Download the version for x86_64 (64-bit Intel/AMD), or use the Flatpak."),
    Explanation(r"\.exe|windows (app|program)|is not a valid",
                "This is a Windows program. SCOUTHUB can run many of them with its compatibility layer.",
                "Install Bottles from Software, then open the .exe with it. Test unknown files with Safe Open first."),
]


def explain(text: str) -> list[Explanation]:
    """All catalog entries that match the error text, best first."""
    low = text.lower()
    return [e for e in CATALOG if re.search(e.pattern, low)]


def looks_like_error(text: str) -> bool:
    low = text.lower()
    return bool(re.search(r"error|failed|denied|not found|cannot|can't|unable|refused|fault|"
                          r"timed out|killed|exception|errno|warning:", low)) or bool(explain(text))
