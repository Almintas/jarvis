from jarvis.learned import LearnedCommands

RAID = {"tool": "launch_app", "app_id": "raid", "ok": True, "via": "pro"}


def test_learns_after_two_identical_answers(tmp_path):
    lc = LearnedCommands(tmp_path / "l.json")
    lc.observe("Palaesku Raid.", [RAID])
    assert lc.match("Palaesku Raid.") is None  # vieno karto neužtenka
    lc.observe("palaesku raid", [RAID])
    assert lc.match("Palaesku Raid!") == ("launch_app", {"app_id": "raid"})
    # išlieka po perkrovimo
    assert LearnedCommands(tmp_path / "l.json").match("palaesku raid") == ("launch_app", {"app_id": "raid"})


def test_different_answer_resets(tmp_path):
    lc = LearnedCommands(tmp_path / "l.json")
    lc.observe("Iščiung kreid.", [RAID])
    lc.observe("Iščiung kreid.", [{"tool": "close_app", "app_id": "raid", "ok": True}])
    lc.observe("Iščiung kreid.", [{"tool": "close_app", "app_id": "raid", "ok": True}])
    assert lc.match("Iščiung kreid.") == ("close_app", {"app_id": "raid"})
    lc.observe("Iščiung kreid.", [RAID, {"tool": "list_windows", "ok": True}])  # Claude elgėsi kitaip
    assert lc.match("Iščiung kreid.") is None


def test_does_not_learn_unsafe_failed_or_short(tmp_path):
    lc = LearnedCommands(tmp_path / "l.json")
    for _ in range(3):
        lc.observe("išjunk kompiuterį dabar", [{"tool": "power_control", "action": "shutdown", "ok": True}])
        lc.observe("atidaryk andoriu", [{"tool": "open_program", "name": "Android", "ok": False}])
        lc.observe("Atidaryk.", [{"tool": "open_website", "target": "youtube", "ok": True}])
    assert lc.known() == []


def test_forget_tool(tmp_path):
    lc = LearnedCommands(tmp_path / "l.json")
    vac = {"tool": "vacuum", "action": "stop", "ok": True}
    lc.observe("išjunk širblin", [vac])
    lc.observe("išjunk širblin", [vac])
    assert "Išmokau 1" in lc.tool().run({"action": "list"})
    assert lc.tool().run({"action": "forget"}) == "Pamiršau išmoktas komandas (1)."
    assert lc.match("išjunk širblin") is None
