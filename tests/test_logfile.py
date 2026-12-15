import logging
import logging.config
import sys
import threading

from jarvis import logfile


def test_setup_writes_messages_and_crashes_to_file(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_LOG_DIR", str(tmp_path))
    root = logging.getLogger()
    before = list(root.handlers)
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    monkeypatch.setattr(threading, "excepthook", lambda a: None)
    try:
        logfile.setup("jarvis-test")
        logging.getLogger("jarvis.test").warning("Siurbikas neatsako")
        try:
            raise RuntimeError("bum")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
    finally:
        for h in root.handlers[len(before):]:
            h.close()
            root.removeHandler(h)
    text = (tmp_path / "jarvis-test.log").read_text(encoding="utf-8")
    assert "Siurbikas neatsako" in text
    assert "RuntimeError: bum" in text


def test_uvicorn_config_adds_file_handler(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_LOG_DIR", str(tmp_path))
    config = logfile.uvicorn_config("jarvis-server")
    assert "file" in config["loggers"]["uvicorn"]["handlers"]
    assert config["handlers"]["file"]["filename"].endswith("jarvis-server.log")
    assert config["root"]["handlers"] == ["default", "file"]
    assert config["loggers"]["httpx"]["level"] == "WARNING"  # be slaptų adresų ir apklausų šiukšlių


def test_setup_hides_http_request_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_LOG_DIR", str(tmp_path))
    root = logging.getLogger()
    before = list(root.handlers)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    try:
        logfile.setup("jarvis-quiet")
        logging.getLogger("httpx").info("HTTP Request: GET https://calendar.google.com/private-secret/basic.ics")
        logging.getLogger("httpx").warning("ryšys nutrūko")
    finally:
        for h in root.handlers[len(before):]:
            h.close()
            root.removeHandler(h)
        logging.getLogger("httpx").setLevel(logging.NOTSET)
    text = (tmp_path / "jarvis-quiet.log").read_text(encoding="utf-8")
    assert "private-secret" not in text and "ryšys nutrūko" in text
