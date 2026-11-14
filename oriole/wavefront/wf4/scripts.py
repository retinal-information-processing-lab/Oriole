"""The JavaScript Oriole has Wavefront IV run: one phase mask (DHgui GeneratePhaseMasks), a spot shown without saving
it (the calibration), a Load (Plerion's), the tick of its Tcp server. Its script commands are the <scriptEngine> entries of invoke.xml in wfdIV.cfg.

Wavefront's pattern (profile) list, as tried on the rig: a computed or loaded pattern takes the lowest free ID (the
number shown in the list); saveProfile(0) saves it only when that is 0, and deleteProfile(n) deletes the pattern of ID
n (not the n-th one; an ID not there does nothing). DHgui's scripts end with deleteProfile(0), so one pattern left in
the list (made by hand, loaded, a mask not saved) makes every following mask take ID 1 or more and none is saved. There
is no script command to empty the list: every ID is deleted, first thing.
"""
from __future__ import annotations

LIST_IDS = 500                       # pattern IDs 0..LIST_IDS deleted to empty Wavefront's list (0.7 ms each)
EMPTY_LIST = f"for (var id = 0; id <= {LIST_IDS}; id++) {{ deleteProfile(id); }}"
# Ticks Tcp server in Wavefront's Script engine dialog, as a click would (the three sources are exclusive): a script
# run from the script folder while Wavefront is in auto-load mode, as it starts with [scriptEngine] autoload=true
TICK_JS = ('var k = scriptEngine.getUi().findChildren(); for (var i = 0; i < k.length; i++) '
           '{ if (k[i].objectName == "tcpServerQckx" && !k[i].checked) { k[i].click(); } }')


def mask_script(profile: str, x_um: float, y_um: float, diameter_um: float) -> str:
    """Compute and save the phase mask of one spot at full power (DHgui GeneratePhaseMasks), Wavefront's pattern
    list emptied first so that the spot's pattern is ID 0, the one saveProfile(0) saves."""
    lines = [EMPTY_LIST, "cleanAllBlob();", "selectTool(2);", f'setProfileName("{profile}");', "selectTool(2);",
             "setIntensity(1);", f"drawSpot({x_um:.4f},{y_um:.4f},{diameter_um:.4f});", "proceedPhp();",
             "var date = new Date();", "var curDate = null;",      # DHgui waits 1 s before saving
             "do { curDate = new Date(); }", "while(curDate-date < 1000);",
             "saveProfile(0);", "deleteProfile(0);"]
    return "\n".join(lines) + "\n"


def spot_script(x_um: float, y_um: float, diameter_um: float) -> str:
    """Show one spot at full power on the SLM, nothing saved (the automatic calibration): the mask script up to its
    computation, no name, no wait, no save. Its pattern stays in the list (ID 0, on the SLM) until the next script,
    which empties the list first like every script here."""
    lines = [EMPTY_LIST, "cleanAllBlob();", "selectTool(2);", "setIntensity(1);",
             f"drawSpot({x_um:.4f},{y_um:.4f},{diameter_um:.4f});", "proceedPhp();"]
    return "\n".join(lines) + "\n"


def load_script(png_path) -> str:
    """Show a saved phase mask on the SLM (Plerion modules/slm.py), Wavefront's pattern list emptied first: the
    loaded mask is then its only pattern, ID 0."""
    escaped = str(png_path).replace("\\", "\\\\")
    return f'{EMPTY_LIST}\ncleanAllBlob();\nloadProfile("{escaped}", 2);\n'
