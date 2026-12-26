"""Records and beacons from pagehide handlers whose process shuts down."""

from pathlib import Path
from typing import List, Tuple

import pytest
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.support.expected_conditions import title_is
from selenium.webdriver.support.ui import WebDriverWait

from openwpm.command_sequence import CommandSequence
from openwpm.commands.browser_commands import (
    set_unused_process_grace,
    tab_restart_browser,
)
from openwpm.commands.types import BaseCommand
from openwpm.utilities import db_utils

from .conftest import FullConfig, TaskManagerCreator
from .utilities import ServerUrls


class WaitForReturnCommand(BaseCommand):
    def execute(self, webdriver, browser_params, manager_params, extension_socket):
        WebDriverWait(webdriver, 10).until(title_is("returned"))


class CloseTabCommand(BaseCommand):
    def execute(self, webdriver, browser_params, manager_params, extension_socket):
        set_unused_process_grace(webdriver, browser_params, 1000)
        tab_restart_browser(webdriver)


class FailWhileClosingCommand(BaseCommand):
    def execute(self, webdriver, browser_params, manager_params, extension_socket):
        set_unused_process_grace(webdriver, browser_params, 1000)
        # Firefox would do this itself a moment later.
        with webdriver.context(webdriver.CONTEXT_CHROME):
            webdriver.execute_script("Services.prefs.savePrefFile(null);")
        raise WebDriverException("closing failed")


@pytest.fixture(params=["js_instrument", "stealth_js_instrument"])
def params(request: pytest.FixtureRequest, default_params: FullConfig) -> FullConfig:
    manager_params, browser_params = default_params
    manager_params.num_browsers = 1
    setattr(browser_params[0], request.param, True)
    browser_params[0].http_instrument = True
    return manager_params, browser_params[:1]


def _query_strings(db: Path, query: str) -> List[Tuple[str, ...]]:
    rows = db_utils.query_db(db, query, as_tuple=True)
    return sorted(tuple(url.partition("?")[2] for url in row) for row in rows)


def _cookie_reads(db: Path) -> List[Tuple[str, ...]]:
    """The visit and the document of each record, by their query strings."""
    return _query_strings(
        db,
        "SELECT site_url, document_url FROM javascript JOIN site_visits"
        " USING (visit_id) WHERE symbol = 'window.document.cookie'",
    )


def _beacons(db: Path) -> List[Tuple[str, ...]]:
    return _query_strings(
        db,
        "SELECT site_url, url FROM http_responses JOIN site_visits"
        " USING (visit_id) WHERE url LIKE '%/pagehide_beacon?%'",
    )


def test_next_visit(
    params: FullConfig, task_manager_creator: TaskManagerCreator, server: ServerUrls
) -> None:
    manager, db = task_manager_creator(params)
    with manager:
        for i in range(2):
            cs = CommandSequence(
                f"http://pagehide{i}.localhost:{server.port}"
                f"/test_pages/pagehide_handler.html?{i}"
            )
            cs.get()
            manager.execute_command_sequence(cs)
    assert _cookie_reads(db) == [("0", "0"), ("1", "1")]
    assert _beacons(db) == [("0", "0"), ("1", "1")]


def test_endless_handler(
    params: FullConfig, task_manager_creator: TaskManagerCreator, server: ServerUrls
) -> None:
    """An endless handler is ended before it blocks the browser."""
    manager, db = task_manager_creator(params)
    with manager:
        cs = CommandSequence(
            f"http://pagehide.localhost:{server.port}"
            "/test_pages/pagehide_handler.html?endless"
        )
        cs.get()
        # Not left to FinalizeCommand, which can exceed its 10 s for other reasons.
        cs.append_command(CloseTabCommand(), timeout=20)
        manager.execute_command_sequence(cs)
    assert _cookie_reads(db) == [("endless", "endless")]
    assert _beacons(db) == [("endless", "endless")]
    assert db_utils.query_db(
        db,
        "SELECT command_status FROM crawl_history WHERE command = 'CloseTabCommand'",
        as_tuple=True,
    ) == [("ok",)]


def test_return_during_visit(
    params: FullConfig, task_manager_creator: TaskManagerCreator, server: ServerUrls
) -> None:
    """The delay is off during a visit, also after a visit that failed with it on."""
    manager, db = task_manager_creator(params)
    with manager:
        for fail in (False, True, False):
            cs = CommandSequence(
                f"http://pagehide.localhost:{server.port}"
                "/test_pages/pagehide_return.html"
            )
            cs.get(timeout=30)
            cs.append_command(WaitForReturnCommand(), timeout=20)
            if fail:
                cs.append_command(FailWhileClosingCommand(), timeout=20)
            manager.execute_command_sequence(cs)
    assert (
        db_utils.query_db(
            db,
            "SELECT command_status FROM crawl_history"
            " WHERE command = 'WaitForReturnCommand'",
            as_tuple=True,
        )
        == [("ok",)] * 3
    )
