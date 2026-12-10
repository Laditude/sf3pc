"""pcapp: SF3PC's part of the one builder app (docs/INSTALL.md "The one app and pcapp"; the contract: CONTRACT.md beside
this file).

The builder's server.py (SF3Sync tools/builder) finds this package through SF3PC_INSTALLER (the folder holding it: the
bundle's installer\\, or a checkout's tools/installer), imports it and calls attach(ctx) once. What it gets back serves the
PC's parts of the page: the /api/pc/* routes, the plan, state, names, selection and folder-dialog hooks, the PC's words and
the PC panels' files (/pc/).

    import pcapp
    out = pcapp.attach(ctx)          # ctx.version must be one of pcapp.KNOWN_VERSIONS, else pcapp.Refused (its text: the page's)

The modules: words (the installer's wording file), dialogs (Windows' folder and file dialogs through PowerShell), setup_core
(setup's logic: folders, discs, the install's arguments), core (the launcher's logic: the install record, profiles, the plan's
PC layer, the switches, sf3pc.ini, Launch) and app (attach: the routes and hooks over those). Setup's window (gui/server.py)
and the launcher (gui/launcher.py) call the same modules until the one app ships.
"""
import os, sys

CONTRACT_VERSION = 1                 # the attach contract this package speaks (CONTRACT.md)
KNOWN_VERSIONS = (1,)                # the builder's ctx.version values it takes

_INSTALLER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _INSTALLER not in sys.path: sys.path.insert(0, _INSTALLER)     # (shared, profdata, banks, folderdisc: tools/installer's own)


class Refused(RuntimeError):
    """attach refuses the builder's ctx (an unknown contract version, or a ctx without what the contract names); str() is a
    sentence for the page"""


def attach(ctx):
    """the out-dict of CONTRACT.md for the builder's CTX; Refused when its version is not one this package knows"""
    from . import app
    return app.attach(ctx)
