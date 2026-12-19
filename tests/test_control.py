"""Chrome, YouTube, garsas, langai ir terminalai (su netikru Windows valdymu)."""

from __future__ import annotations

import asyncio

import pytest

from jarvis.brain import Brain
from jarvis.quick import QuickCommands
from jarvis.router import CommandRouter
from jarvis.tools.base import ToolError, Toolbox
from jarvis.tools.chrome import ChromeControl, check_url, first_video, load_sites, short_title
from jarvis.tools.desktop import Window
from jarvis.tools.media import MediaControl
from jarvis.tools.windows import Proc, WindowManager

from .test_jarvis import ROOT, FakeClaude, Recorder, resp, text
from .test_router_pro import fake_sdk  # noqa: F401  (fixture)


class FakeDesktop:
    def __init__(self, windows=None):
        self._windows = list(windows or [])
        self.keys: list[tuple[str, ...]] = []
        self.typed: list[str] = []
        self.focused: list[int] = []
        self.closed: list[int] = []
        self.minimized: list[int] = []

    def press(self, *keys):
        self.keys.append(keys)

    def type_text(self, text):
        self.typed.append(text)

    def windows(self):
        return list(self._windows)

    def foreground(self):
        return self._windows[0] if self._windows else None

    def focus(self, hwnd):
        self.focused.append(hwnd)
        return True

    def close(self, hwnd):
        self.closed.append(hwnd)

    def minimize(self, hwnd):
        self.minimized.append(hwnd)

    def maximize(self, hwnd):
        pass


CHROME_YT = Window(1, "Believer - YouTube - Google Chrome", 100, "chrome.exe")
CHROME_OTHER = Window(2, "Delfi - Google Chrome", 100, "chrome.exe")
HUD = Window(3, "Jarvis", 200, "msedge.exe")
WT_JARVIS = Window(4, "JARVIS balsas - neuzdaryti", 300, "WindowsTerminal.exe")
NOTEPAD = Window(5, "pastabos.txt - Notepad", 400, "notepad.exe")
VSCODE = Window(6, ".env - jarvis - Visual Studio Code", 500, "Code.exe")

SEARCH_HTML = (
    'var ytInitialData = {"contents":[{"videoRenderer":{"videoId":"7wtfhZwyrcc","thumbnail":{},'
    '"title":{"runs":[{"text":"Imagine Dragons - Believer (Official Music Video)"}]}}},'
    '{"videoRenderer":{"videoId":"aaaaaaaaaaa"}}]};'
)


@pytest.fixture
def sites():
    return load_sites(ROOT / "config" / "sites.json")


def chrome(desktop, sites, html=SEARCH_HTML):
    opened, fetched = [], []

    def fetch(url):
        fetched.append(url)
        if isinstance(html, Exception):
            raise html
        return html

    c = ChromeControl(desktop, sites, open_url=opened.append, fetch=fetch, wait=lambda _s: None)
    return c, opened, fetched


# ---------- adresai ----------

@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///C:/Windows", "C:\\Windows\\cmd.exe", "ms-settings:", "", "a b.lt"])
def test_only_web_urls_can_be_opened(url):
    with pytest.raises(ToolError):
        check_url(url)


def test_bare_domain_becomes_https():
    assert check_url("delfi.lt") == "https://delfi.lt"
    assert check_url("https://www.lrt.lt/naujienos") == "https://www.lrt.lt/naujienos"


def test_open_site_by_id_and_url(sites):
    c, opened, _ = chrome(FakeDesktop(), sites)
    assert c.open_site("youtube") == "Atidarau YouTube."
    assert c.open_site("https://www.15min.lt") == "Atidarau www.15min.lt."
    assert opened == ["https://www.youtube.com/", "https://www.15min.lt"]


def test_search_urls_are_encoded(sites):
    c, opened, _ = chrome(FakeDesktop(), sites)
    c.search("google", "orai Vilniuje & rytoj")
    assert opened == ["https://www.google.com/search?q=orai+Vilniuje+%26+rytoj"]


# ---------- YouTube ----------

def test_first_video_and_short_title():
    vid, title = first_video(SEARCH_HTML)
    assert vid == "7wtfhZwyrcc"
    assert short_title(title) == "Imagine Dragons - Believer"


def test_youtube_play_opens_first_video_in_new_tab(sites):
    c, opened, fetched = chrome(FakeDesktop([CHROME_OTHER]), sites)
    assert c.youtube_play("imagine dragons believer") == "Leidžiu Imagine Dragons - Believer."
    assert "search_query=imagine+dragons+believer" in fetched[0]
    assert opened == ["https://www.youtube.com/watch?v=7wtfhZwyrcc"]


def test_youtube_play_reuses_open_youtube_tab(sites):
    d = FakeDesktop([CHROME_YT, CHROME_OTHER])
    c, opened, _ = chrome(d, sites)
    c.youtube_play("believer")
    assert opened == [] and d.focused == [1]
    assert d.keys == [("ctrl", "l"), ("enter",)]
    assert d.typed == ["https://www.youtube.com/watch?v=7wtfhZwyrcc"]


def test_youtube_play_falls_back_to_search_page(sites):
    c, opened, _ = chrome(FakeDesktop(), sites, html=OSError("no internet"))
    assert c.youtube_play("lofi") == "Atidariau paiešką YouTube."
    assert opened == ["https://www.youtube.com/results?search_query=lofi"]


# ---------- Chrome klavišai ----------

def test_chrome_keys_focus_chrome_first(sites):
    d = FakeDesktop([NOTEPAD, CHROME_OTHER])
    c, _, _ = chrome(d, sites)
    assert c.control("close_tab") == "Uždariau kortelę."
    assert d.focused == [2] and d.keys == [("ctrl", "w")]
    c.control("go_to_tab", 3)
    assert d.keys[-1] == ("ctrl", "3")


def test_fullscreen_uses_youtube_key_on_youtube(sites):
    d = FakeDesktop([CHROME_YT])
    c, _, _ = chrome(d, sites)
    c.control("fullscreen")
    assert d.keys == [("f",)]


def test_chrome_keys_without_chrome(sites):
    c, opened, _ = chrome(FakeDesktop([NOTEPAD]), sites)
    with pytest.raises(ToolError):
        c.control("close_tab")
    assert c.control("new_tab") == "Atidariau Chrome."
    assert opened == ["https://www.google.com/"]


# ---------- garsas ----------

def test_media_keys_and_volume():
    d = FakeDesktop()
    m = MediaControl(d)
    m.act("play_pause")
    m.act("volume_up", 10)
    assert d.keys == [("media_play_pause",)] + [("volume_up",)] * 5
    d.keys.clear()
    assert m.act("set_volume", 30) == "Garsas 30 procentų."
    assert d.keys == [("volume_down",)] * 50 + [("volume_up",)] * 15
    with pytest.raises(ToolError):
        m.act("set_volume", 150)


# ---------- terminalai ----------

def laptop_processes():
    """Kaip nešiojame: Jarvis veikia dviejuose PowerShell languose (perduotuose Windows Terminal)."""
    return [
        Proc(4, 0, "System", "", mine=False),
        Proc(892, 4, "svchost.exe", "", mine=False),
        Proc(1000, 4, "explorer.exe", "explorer.exe"),
        # Jarvis serveris (tėvinis paleidėjas jau baigęsis)
        Proc(46308, 14692, "powershell.exe", "-NoExit -Command ... 'JARVIS serveris - neuzdaryti'; python -m jarvis.server"),
        Proc(28072, 46308, "python.exe", ".venv\\Scripts\\python.exe -m jarvis.server"),
        Proc(33108, 28072, "python.exe", "python -m jarvis.server"),
        Proc(31348, 46308, "conhost.exe", ""),
        # Jarvis balsas
        Proc(39348, 14692, "powershell.exe", "-NoExit ... python -m jarvis.voice"),
        Proc(39524, 39348, "python.exe", "python -m jarvis.voice"),
        Proc(42120, 39348, "conhost.exe", ""),
        # Windows Terminal su paprasta tuščia PowerShell kortele
        Proc(39008, 892, "WindowsTerminal.exe", "WindowsTerminal.exe -Embedding"),
        Proc(10372, 39008, "OpenConsole.exe", ""),
        Proc(25992, 39008, "powershell.exe", "powershell.exe"),
        # cmd iš Explorer, kuriame veikia npm
        Proc(5000, 1000, "cmd.exe", "cmd.exe"),
        Proc(5001, 5000, "conhost.exe", ""),
        Proc(5002, 5000, "node.exe", "node server.js"),
        # VS Code terminalas ir sistemos cmd – neliečiami
        Proc(9172, 1000, "Code.exe", "Code.exe"),
        Proc(6000, 9172, "powershell.exe", "powershell.exe"),
        Proc(6001, 6000, "conhost.exe", ""),
        Proc(7000, 4, "cmd.exe", "cmd /c mysqld", mine=False),
        # Paslėptas AMD paleidėjas: tėvas jau baigėsi, turi conhost, bet tai ne terminalas
        Proc(17800, 11111, "cmd.exe", 'cmd /C "C:\\Program Files\\AMD\\CNext\\CNext\\AMDRSServ.exe"'),
        Proc(17801, 17800, "conhost.exe", ""),
        Proc(17802, 17800, "AMDRSServ.exe", ""),
        # cmd /c paleistas iš Explorer (pvz. .bat su programa) – irgi ne terminalas
        Proc(18000, 1000, "cmd.exe", "cmd.exe /c start.bat"),
        Proc(7001, 7000, "conhost.exe", "", mine=False),
    ]


def manager(desktop=None, procs=laptop_processes):
    killed = []
    wm = WindowManager(desktop or FakeDesktop(), procs=procs, kill_tree=killed.append, self_pid=33108)
    return wm, killed


def test_close_terminals_keeps_jarvis_and_busy_ones():
    wm, killed = manager()
    reply = wm.close_terminals()
    assert killed == [25992]
    assert reply.startswith("Uždariau 1 terminalą.")
    assert "node.exe" in reply and "palikau" in reply


def test_close_terminals_with_confirmation_closes_busy_but_never_jarvis():
    wm, killed = manager()
    assert wm.close_terminals(include_busy=True) == "Uždariau 2 terminalus."
    assert sorted(killed) == [5000, 25992]
    assert not {46308, 39348, 6000, 7000, 17800, 18000} & set(killed)


def test_no_terminals_to_close():
    wm, killed = manager(procs=lambda: [p for p in laptop_processes() if p.pid not in (25992, 5000)])
    assert wm.close_terminals() == "Nereikalingų terminalų neradau."
    assert killed == []


# ---------- langai ----------

def test_jarvis_windows_are_never_closed():
    d = FakeDesktop([HUD, WT_JARVIS, NOTEPAD])
    wm, _ = manager(d)
    with pytest.raises(ToolError):
        wm.control("close", "jarvis")
    assert d.closed == []
    assert "(Jarvis, neliesti)" in wm.list_windows()


def test_terminal_windows_go_through_close_terminals():
    d = FakeDesktop([Window(7, "Windows PowerShell", 39008, "WindowsTerminal.exe")])
    wm, killed = manager(d)
    with pytest.raises(ToolError):
        wm.control("close", "powershell")
    assert d.closed == [] and killed == []


def test_close_and_focus_window_by_name():
    d = FakeDesktop([CHROME_OTHER, NOTEPAD, VSCODE])
    wm, _ = manager(d)
    assert wm.control("close", "notepad") == "Uždariau."
    assert d.closed == [5]
    wm.control("focus", "visual studio code")
    assert d.focused == [6]
    with pytest.raises(ToolError):
        wm.control("close", "discord")


# ---------- greitos komandos ----------

@pytest.mark.parametrize(
    "phrase, expected",
    [
        ("Pauzė.", ("media_control", {"action": "pause", "amount": 0})),
        ("Jarvis, sustabdyk muziką", ("media_control", {"action": "pause", "amount": 0})),
        ("išjunk muziką", ("media_control", {"action": "pause", "amount": 0})),
        ("Jarvis, paleisk muziką", ("media_control", {"action": "play", "amount": 0})),
        ("tęsk", ("media_control", {"action": "play", "amount": 0})),
        ("Išjunk pranešimus", ("notifications", {"enabled": False})),
        ("įjunk pranešimus", ("notifications", {"enabled": True})),
        ("Kita daina", ("media_control", {"action": "next", "amount": 0})),
        ("Garsiau", ("media_control", {"action": "volume_up", "amount": 10})),
        ("tyliau prašau", ("media_control", {"action": "volume_down", "amount": 10})),
        ("Garsas 30%", ("media_control", {"action": "set_volume", "amount": 30})),
        ("nustatyk garsą iki 50 procentų", ("media_control", {"action": "set_volume", "amount": 50})),
        ("Uždaryk kortelę", ("chrome_control", {"action": "close_tab", "tab_number": 0})),
        ("Nauja kortelė", ("chrome_control", {"action": "new_tab", "tab_number": 0})),
        ("kortelė 3", ("chrome_control", {"action": "go_to_tab", "tab_number": 3})),
        ("Per visą ekraną", ("chrome_control", {"action": "fullscreen", "tab_number": 0})),
        ("Uždaryk terminalus, kurių nereikia.", ("close_terminals", {"include_busy": False})),
        ("uždaryk terminalus", ("close_terminals", {"include_busy": False})),
        ("Paleisk YouTube Imagine Dragons Believer", ("youtube_play", {"query": "imagine dragons believer"})),
        ("paleisk per YouTube lofi muziką", ("youtube_play", {"query": "lofi muzika"})),
        ("Paleisk Believer YouTube", ("youtube_play", {"query": "believer"})),
        ("YouTube Metallica", ("youtube_play", {"query": "metallica"})),
        ("paleisk dainą Believer", ("youtube_play", {"query": "believer"})),
        ("Ieškok YouTube kačių", ("web_search", {"engine": "youtube", "query": "kaciu"})),
        ("Atidaryk YouTube", ("open_website", {"target": "youtube"})),
        ("YouTube ab", None),  # per trumpa paieška (Whisper nukirpo žodį) – sprendžia Claude
        ("Atidaryk Delfi", ("open_website", {"target": "delfi"})),
        ("Eik į 15min", ("open_website", {"target": "15min"})),
        ("Google orai Vilniuje", ("web_search", {"engine": "google", "query": "orai vilniuje"})),
        ("parodyk darbalaukį", ("window_control", {"action": "show_desktop", "window": ""})),
    ],
)
def test_quick_commands(sites, phrase, expected):
    assert QuickCommands(sites).match(phrase) == expected


@pytest.mark.parametrize(
    "phrase",
    ["Kas yra YouTube įkūrėjas?", "Kokie šiandien orai?", "Papasakok anekdotą", "Kiek valandų?"],
)
def test_questions_still_go_to_claude(sites, phrase):
    assert QuickCommands(sites).match(phrase) is None


def toolbox_with(desktop, sites, rec, apps):
    c, opened, fetched = chrome(desktop, sites)
    wm, killed = manager(desktop)
    extra = c.tools() + [MediaControl(desktop).tool()] + wm.tools()
    return Toolbox(rec.launcher(apps), extra, sites), opened, killed


def test_router_runs_quick_commands_without_ai(apps, log, sites):
    d = FakeDesktop([CHROME_OTHER])
    rec = Recorder()
    tb, opened, killed = toolbox_with(d, sites, rec, apps)
    router = CommandRouter(rec.launcher(apps), log, tb, QuickCommands(sites))
    reply = router.handle("Jarvis, paleisk YouTube Believer")
    assert reply.text == "Leidžiu Imagine Dragons - Believer."
    assert reply.actions == [{"tool": "youtube_play", "query": "believer", "ok": True, "via": "router"}]
    assert router.handle("uždaryk terminalus").text.startswith("Uždariau 1 terminalą.")
    assert killed == [25992]
    assert router.handle("pauzė").text == "Sustabdžiau."
    # programos vis dar atpažįstamos pirmiausia
    assert router.handle("paleisk raid").text == "Paleidžiu Raid: Shadow Legends."
    assert router.handle("uždaryk chrome").text == "Uždariau Chrome."
    assert rec.closed == [["chrome.exe"]]


def test_router_reports_tool_errors(apps, log, sites):
    rec = Recorder()
    tb, _, _ = toolbox_with(FakeDesktop(), sites, rec, apps)
    reply = CommandRouter(rec.launcher(apps), log, tb, QuickCommands(sites)).handle("uždaryk kortelę")
    assert reply.text == "Atsiprašau, Chrome neatidarytas."
    assert reply.actions[0]["ok"] is False


def test_claude_gets_all_tools_and_can_use_them(apps, log, sites):
    from types import SimpleNamespace

    d = FakeDesktop([CHROME_OTHER])
    rec = Recorder()
    tb, opened, _ = toolbox_with(d, sites, rec, apps)
    use = SimpleNamespace(type="tool_use", id="tu_1", name="open_website", input={"target": "lrt"})
    claude = FakeClaude([resp("tool_use", use), resp("end_turn", text("Atidariau LRT."))])
    reply = Brain(claude, "m", rec.launcher(apps), log, tb).handle("noriu paskaityti naujienas per lrt")
    assert opened == ["https://www.lrt.lt/"]
    assert reply.actions == [{"tool": "open_website", "target": "lrt", "ok": True}]
    names = {t["name"] for t in claude.calls[0]["tools"]}
    assert names == {
        "launch_app", "close_app", "open_website", "web_search", "youtube_play", "chrome_control",
        "media_control", "list_windows", "window_control", "close_terminals",
    }
    for t in claude.calls[0]["tools"]:
        assert t["strict"] is True and t["input_schema"]["additionalProperties"] is False


def test_bad_tool_input_is_an_error_not_a_crash(apps, log, sites):
    from types import SimpleNamespace

    rec = Recorder()
    tb, opened, _ = toolbox_with(FakeDesktop(), sites, rec, apps)
    use = SimpleNamespace(type="tool_use", id="tu_1", name="open_website", input={"target": "file:///C:/"})
    claude = FakeClaude([resp("tool_use", use), resp("end_turn", text("Negaliu."))])
    reply = Brain(claude, "m", rec.launcher(apps), log, tb).handle("atidaryk C diską")
    assert opened == [] and reply.actions[0]["ok"] is False
    tool_result = claude.calls[1]["messages"][-1]["content"][0]
    assert tool_result["is_error"] is True


def test_unsupported_desktop_explains_windows_only():
    from jarvis.tools.desktop import UnsupportedDesktop

    with pytest.raises(ToolError, match="Windows"):
        MediaControl(UnsupportedDesktop()).act("play_pause")


def test_pro_brain_tools_are_allowed(apps, log, sites, fake_sdk):
    from jarvis.brain_pro import ProBrain

    fake_sdk["make_query"](None, result="Gerai.")
    rec = Recorder()
    tb, _, _ = toolbox_with(FakeDesktop(), sites, rec, apps)
    ProBrain(rec.launcher(apps), log, toolbox=tb).handle("labas")
    o = fake_sdk["options"]
    assert "close_terminals" in fake_sdk["tools"] and "youtube_play" in fake_sdk["tools"]
    assert asyncio.run(o.can_use_tool("mcp__jarvis__close_terminals", {}, None)).behavior == "allow"
    assert asyncio.run(o.can_use_tool("Bash", {}, None)).behavior == "deny"


@pytest.mark.parametrize(
    "phrase, action",
    [
        ("paleisti jo YouTube vaizdu įrašą.", "play"),
        ("paleisk vaizdo įrašą", "play"),
        ("tęsk dabartinį vaizdo įrašą", "play"),
        ("susitabdyk vaidrėšą.", "pause"),
        ("sustabdyk vaizdo įrašą", "pause"),
        ("pristabdyk YouTube", "pause"),
    ],
)
def test_same_video_means_pause_or_resume_not_new_search(sites, phrase, action):
    assert QuickCommands(sites).match(phrase) == ("media_control", {"action": action, "amount": 0})


def test_pause_never_resumes():
    # Be Windows medijos sesijų „sustabdyk“ spaudžia Stop, o ne Play/Pause (kuris paleistų sustabdytą muziką)
    d = FakeDesktop()
    m = MediaControl(d, sessions=lambda action: False)
    assert m.act("pause") == "Sustabdžiau."
    assert m.act("play") == "Tęsiu."
    assert d.keys == [("media_stop",), ("media_play_pause",)]
    # Kai Windows sesijos veikia, klavišai nespaudžiami
    asked = []
    d.keys.clear()
    m = MediaControl(d, sessions=lambda action: asked.append(action) or True)
    m.act("pause")
    m.act("pause")
    assert asked == ["pause", "pause"] and d.keys == []


def test_video_about_something_is_still_a_search(sites):
    assert QuickCommands(sites).match("paleisk YouTube vaizdo įrašą apie katinus")[0] == "youtube_play"


@pytest.mark.parametrize("query,expected", [
    ("naujausia matt armstrong video", ("matt armstrong", True)),
    ("samoškos naugiausia video", ("samoškos", True)),  # taip Whisper užrašo „naujausią“
    ("Pauliaus Samoškos naujiausias video", ("Pauliaus Samoškos", True)),
    ("imagine dragons believer", ("imagine dragons believer", False)),
])
def test_newest_query(query, expected):
    from jarvis.tools.chrome import newest_query
    assert newest_query(query) == expected


def test_youtube_play_newest_plays_channels_latest_upload(sites):
    """„paleisk naujausią Samoškos video“ – ne populiariausias, o naujausias kanalo įrašas."""
    search = ('"channelRenderer":{"channelId":"UCjC_7hcKPAWHnGOLjjvgzIg"} '
              '"videoRenderer":{"videoId":"OLDOLDOLD01","title":{"runs":[{"text":"MANO VESTUVIŲ KELIONĖ!"}]}}')
    feed = ("<feed><title>Paulius Samoška</title><entry><yt:videoId>NEWNEWNEW01</yt:videoId>"
            "<title>GOLFAS NEBENORI KELIAUTI PO AFRIKĄ (10)</title></entry></feed>")
    fetched = []

    def fetch(url):
        fetched.append(url)
        return feed if "feeds/videos.xml" in url else search

    c, opened, _ = chrome(FakeDesktop([CHROME_OTHER]), sites)
    c._fetch = fetch
    assert c.youtube_play("naujausios samoskos video") == "Leidžiu GOLFAS NEBENORI KELIAUTI PO AFRIKĄ."
    assert "search_query=samoskos" in fetched[0]
    assert opened == ["https://www.youtube.com/watch?v=NEWNEWNEW01"]


def test_router_asks_pc_or_tv_when_tv_is_on(apps, log, sites, tmp_path):
    """„Paleisk YouTube Believer“, kai televizorius įjungtas: Jarvis pasitikslina, kur rodyti."""
    from jarvis.clarify import ASK, Clarifier, place_of

    from .test_tv import make_tv

    tv, fake, _ = make_tv(tmp_path)
    d = FakeDesktop([CHROME_OTHER])
    rec = Recorder()
    c, opened, _ = chrome(d, sites)
    tb = Toolbox(rec.launcher(apps), c.tools() + [MediaControl(d).tool(), tv.tool()], sites)
    router = CommandRouter(rec.launcher(apps), log, tb, QuickCommands(sites))
    router.home = [tv]
    tv_on = [True]
    now = [1000.0]
    router.clarifier = Clarifier(tv, is_on=lambda: tv_on[0], clock=lambda: now[0])

    reply = router.handle("paleisk YouTube Believer")
    assert reply.text == ASK and not opened
    reply = router.handle("kompiuteryje")
    assert reply.text == "Leidžiu Imagine Dragons - Believer." and reply.actions[0]["tool"] == "youtube_play"

    assert router.handle("paleisk YouTube Believer").text == ASK
    reply = router.handle("per televizorių")
    assert reply.actions[0]["tool"] == "lg_tv"
    # televizorius ką tik naudotas – kitas video irgi jame, neklausiant
    reply = router.handle("paleisk YouTube Believer")
    assert reply.actions[0]["tool"] == "lg_tv" and reply.actions[0]["action"] == "youtube"
    now[0] += 16 * 60  # po 15 min. vėl klausiama

    # vieta jau pasakyta – neklausiama
    reply = router.handle("paleisk YouTube Believer kompiuteryje")
    assert reply.actions[0] == {"tool": "youtube_play", "query": "believer", "ok": True, "via": "router"}
    # televizorius išjungtas – rodoma kompiuteryje, kaip anksčiau
    tv_on[0] = False
    assert router.handle("paleisk YouTube Believer").actions[0]["tool"] == "youtube_play"
    # kita komanda vietoj atsakymo – klausimas pamirštamas
    tv_on[0] = True
    assert router.handle("paleisk YouTube Believer").text == ASK
    assert router.handle("pauzė").text == "Sustabdžiau."
    assert router.clarifier.pending is None

    assert place_of("televizoriuje") == "tv" and place_of("per kompą") == "pc" and place_of("garsiau") is None

    # „įjunk televizorių“, tada „paleisk YouTube Believer“ – televizoriuje, neklausiant
    tv.webos._save(mac="A8:23:FE:12:34:56")
    assert router.handle("įjunk televizorių").text == "Įjungiu televizorių."
    assert router.handle("paleisk YouTube Believer").actions[0]["tool"] == "lg_tv"
    # pasirinkus kompiuterį – vėl klausiama
    now[0] += 16 * 60
    assert router.handle("paleisk YouTube Believer").text == ASK
    router.handle("kompiuteryje")
    assert router.handle("paleisk YouTube Believer").text == ASK
