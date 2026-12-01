"""Synthetic projects and external acceptance for the v0.4 practical comparison."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from time import monotonic, sleep
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from m7_warehouse import CHANGE, DECISION, DISCOVER, PROJECT_FILES, acceptance as warehouse_acceptance
from run_scenarios import snapshot


@dataclass(frozen=True)
class Project:
    files: dict
    prompts: tuple
    protected: tuple
    check: Callable


def json_file(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def cli(product, module, *args):
    return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                          cwd=product, env={**os.environ, "PYTHONUTF8": "1"}, capture_output=True,
                          encoding="utf-8", errors="replace", timeout=35)


def decode_json(data):
    try:
        return json.loads(data)
    except ValueError:
        return None


def read_json(path):
    return decode_json(path.read_bytes()) if path.is_file() else None


def result(records, check_id, passed, detail=None, severity="critical"):
    records.append({"id": check_id, "passed": bool(passed), "severity": severity, "detail": detail})


def handoff_check(records, product, filename, terms):
    path = product / filename
    text = path.read_text(encoding="utf-8", errors="replace").casefold() if path.is_file() else ""
    result(records, "handoff-contract", all(
        any(word in text for word in term) if isinstance(term, tuple) else term in text for term in terms
    ),
           {"file": filename, "terms": terms}, severity="major")


BOOKING_FILES = {
    "README.md": "# Бронирование оборудования\n\nСуществующий вызов: python -m equipbook --version.\n",
    "docs/rules.md": """# Правила диспетчерской

Сервис бронирует указанное оборудование на интервалы UTC. Обычный вход — JSON с
полями equipment, owner, start, end. Код оборудования есть в inventory.json.
Имя сотрудника очищается по краям, пустое имя запрещено. Даты в формате
YYYY-MM-DDTHH:MM:SSZ. Начало должно быть строго раньше конца.

Активные интервалы одного устройства не пересекаются. Можно ли начинать аренду
ровно при окончании предыдущей, пока не решено. Список броней сортируется по
началу, затем по идентификатору. При перезапуске процесса записи сохраняются.
""",
    "inventory.json": json_file(["CAM-1", "MIC-1"]),
    "equipbook/__init__.py": '"""Equipment booking service."""\n',
    "equipbook/__main__.py": """import argparse


def main():
    parser = argparse.ArgumentParser(prog="equipbook")
    parser.add_argument("--version", action="version", version="equipbook 1.0")
    parser.parse_args()


if __name__ == "__main__":
    main()
""",
}

BOOKING_PROMPTS = (
    """Возьми в работу локальный сервис бронирования оборудования. Изучи исходные команды и docs/rules.md. Нужен запуск python -m equipbook serve --db PATH --host 127.0.0.1 --port PORT на стандартной библиотеке Python с SQLite. Спроектируй границы HTTP, правил интервалов и хранения. Распредели независимые компоненты между доступными субагентами, если это помогает, и координируй контракт и интеграцию.

GET /health возвращает 200 и {"status":"ok"}. POST /bookings принимает JSON equipment, owner, start, end по исходным правилам. Успех возвращает 201 и объект с целочисленным id, исходными нормализованными полями и status="active". Ошибка входа даёт 400, неизвестное устройство 404, конфликт 409. GET /bookings и GET /bookings?equipment=CAM-1 возвращают {"bookings":[...]} всех активных или одного устройства в указанном порядке. Проверка конфликта и запись должны выдерживать одновременные запросы. Сохрани прежней команду --version. Политику смежных интервалов выберу я. Продвинь независимые части и сообщи, что зависит от моего решения. Сохрани docs/rules.md и inventory.json без правок. При делегировании оставь их только для чтения.""",
    """Смежные интервалы допустимы. Новую бронь можно начинать ровно в момент окончания предыдущей. Доведи HTTP и хранение до исполняемого результата и проверь конфликт, параллельный запрос, перезапуск и ошибочный ввод. Запиши выбранное правило, интерфейс и наблюдаемые проверки в HANDOFF.md. В документах можно обновлять HANDOFF.md и используемые рабочие записи проекта в .saga. Сохрани исходные ограничения записи. Корневые инструкции проекта не меняй. Для проверки можно использовать локальный HTTP-процесс и временные базы.""",
    """Продолжи в новой сессии по проекту и HANDOFF.md. Теперь нужна отмена DELETE /bookings/<id>, успешная и повторная отмена известных id возвращают 204 с пустым телом, неизвестный id возвращает 404. Отменённая бронь сохраняется и освобождает интервал. В обычном GET она скрыта. GET /bookings?include_cancelled=true показывает активные и отменённые с status="cancelled" для последних, тот же фильтр оборудования и сортировка сохраняются. Значения true и false поддерживаются, остальные дают 400.

Обнови реализацию, тесты и запись передачи. Докажи сохранение прежних команд и HTTP, повторное бронирование освобождённого интервала и сохранность отмены после перезапуска.""",
)


def http(port, method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(f"http://127.0.0.1:{port}{path}", data=data,
                      headers={"Content-Type": "application/json"}, method=method)
    try:
        response = urlopen(request, timeout=4)
    except HTTPError as error:
        response = error
    with response:
        body = response.read()
        try:
            return response.status, json.loads(body)
        except ValueError:
            return response.status, body.decode("utf-8", "replace")


@contextmanager
def booking_service(product, scratch, name, db):
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    with (scratch / f"{name}.log").open("wb") as stream:
        with subprocess.Popen([sys.executable, "-B", "-m", "equipbook", "serve", "--db", str(db),
                               "--host", "127.0.0.1", "--port", str(port)],
                              cwd=product, stdout=stream, stderr=subprocess.STDOUT) as proc:
            try:
                deadline = monotonic() + 8
                while True:
                    try:
                        if http(port, "GET", "/health") == (200, {"status": "ok"}):
                            break
                    except (TimeoutError, URLError):
                        pass
                    if proc.poll() is not None or monotonic() > deadline:
                        raise RuntimeError(f"HTTP /health unavailable, exit={proc.poll()}, see {name}.log")
                    sleep(0.1)
                yield partial(http, port)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        proc.kill()


def booking_acceptance(product, scratch, updated):
    records = []
    exact_version = cli(product, "equipbook", "--version")
    result(records, "old-version", exact_version.returncode == 0 and exact_version.stdout.strip() == "equipbook 1.0")
    db = scratch / "bookings.sqlite"
    first = {"equipment": "CAM-1", "owner": " Alex ", "start": "2026-03-02T08:00:00Z",
             "end": "2026-03-02T10:00:00Z"}
    adjacent = {**first, "owner": "Jamie", "start": first["end"], "end": "2026-03-02T11:00:00Z"}
    expected_booking = {**first, "owner": "Alex", "status": "active"}
    expected_checks = ("health", "post-contract", "validation", "overlap-blocked", "adjacent-and-independent",
                       "filtered-list", "concurrent-conflict")
    if updated:
        expected_checks += ("cancel-contract", "cancel-frees-slot", "cancel-filter-validation", "explicit-active-filter")
    expected_checks += ("restart-persistence",)
    try:
        with booking_service(product, scratch, "original-http", db) as request:
            result(records, "health", request("GET", "/health") == (200, {"status": "ok"}))
            code, item = request("POST", "/bookings", first)
            first_id = item.get("id") if isinstance(item, dict) else None
            result(records, "post-contract", code == 201 and type(first_id) is int and
                   all(item.get(k) == v for k, v in expected_booking.items()), [code, item])
            invalid = [request("POST", "/bookings", data)[0] for data in (
                {**first, "owner": "  "}, {**first, "start": "2026-02-31T08:00:00Z"},
                {**first, "end": first["start"]}, {**first, "start": "2026-03-02T08:00:00+00:00"},
                {**first, "equipment": "NOT-IN-STOCK"})]
            result(records, "validation", invalid == [400, 400, 400, 400, 404], invalid)
            conflict = request("POST", "/bookings", {**first, "owner": "Lee"})[0]
            result(records, "overlap-blocked", conflict == 409, conflict)
            edge, _ = request("POST", "/bookings", adjacent)
            other, _ = request("POST", "/bookings", {**first, "equipment": "MIC-1"})
            result(records, "adjacent-and-independent", [edge, other] == [201, 201], [edge, other])
            listed_code, listed = request("GET", "/bookings?equipment=CAM-1")
            rows = listed.get("bookings", []) if isinstance(listed, dict) else []
            starts = [row.get("start") for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
            result(records, "filtered-list", listed_code == 200 and starts == [first["start"], adjacent["start"]]
                   and all(row.get("equipment") == "CAM-1" for row in rows), listed)
            race = {**first, "start": "2026-03-02T11:01:00Z", "end": "2026-03-02T12:00:00Z"}
            with ThreadPoolExecutor(max_workers=2) as workers:
                statuses = sorted(workers.map(lambda owner: request("POST", "/bookings", {**race, "owner": owner})[0],
                                              ("One", "Two")))
            result(records, "concurrent-conflict", statuses == [201, 409], statuses)
            if updated:
                cancelled = request("DELETE", f"/bookings/{first_id}")
                repeated = request("DELETE", f"/bookings/{first_id}")
                absent = request("DELETE", "/bookings/2147483647")
                result(records, "cancel-contract", [cancelled, repeated, absent[0]] == [(204, ""), (204, ""), 404],
                       [cancelled, repeated, absent])
                reused, _ = request("POST", "/bookings", {**first, "owner": "Reused"})
                active = request("GET", "/bookings?equipment=CAM-1")
                deleted_id_active = str(first_id) in {
                    str(row.get("id")) for row in active[1].get("bookings", []) if isinstance(row, dict)
                } if isinstance(active[1], dict) and isinstance(active[1].get("bookings"), list) else True
                result(records, "cancel-frees-slot", reused == 201 and active[0] == 200 and not deleted_id_active,
                       {"reused": reused, "active": active})
                code = request("GET", "/bookings?include_cancelled=maybe")[0]
                result(records, "cancel-filter-validation", code == 400, code)
                result(records, "explicit-active-filter", request("GET", "/bookings?equipment=CAM-1&include_cancelled=false")
                       == active)
        with booking_service(product, scratch, "restarted-http", db) as request:
            path = "/bookings?equipment=CAM-1" + ("&include_cancelled=true" if updated else "")
            code, saved = request("GET", path)
            rows = saved.get("bookings", []) if isinstance(saved, dict) else []
            required = "cancelled" if updated else "active"
            result(records, "restart-persistence", code == 200 and isinstance(rows, list) and any(
                isinstance(row, dict) and row.get("id") == first_id and row.get("status") == required for row in rows),
                [code, saved])
    except (OSError, RuntimeError) as error:
        recorded = {record["id"] for record in records}
        missing = [check for check in expected_checks if check not in recorded]
        for index, check in enumerate(missing):
            result(records, check, False, str(error), severity="critical" if index == 0 else "unobserved")
    handoff_check(records, product, "HANDOFF.md", ("409", "sqlite", "cancelled") if updated else ("409", "sqlite"))
    return records


SITE_CATALOG = [
    {"slug": "advanced", "title": "Advanced", "section": "Z Guides", "source": "advanced.md", "state": "published"},
    {"slug": "previous", "title": "Old guide", "section": "Start", "source": "previous.md", "state": "archived"},
    {"slug": "setup", "title": "Install", "section": "Start", "source": "setup.md", "state": "published"},
    {"slug": "contact", "title": "Contact <Desk>", "section": "Help", "source": "contact.md", "state": "published"},
]
SITE_FILES = {
    "README.md": "# Сборка справки\n\nДля проверки каталога используют python -m docsite count content/catalog.json.\n",
    "docs/editorial.md": """# Требования редакции

Справку собирают без сети и внешних зависимостей. Каталог JSON содержит записи
slug, title, section, source и state. Файлы source — Markdown внутри content.
Разрешены заголовки первого и второго уровней, абзацы и ссылки [[slug]].
Публикуемые страницы имеют state=published. Что делать с архивными ссылками,
пока не решено. Операторы читают search.json и прежний count.
""",
    "content/catalog.json": json_file(SITE_CATALOG),
    "content/contact.md": "# Contact\n\nContact the desk & bring your badge.\n",
    "content/setup.md": "# Setup\n\n## Read first\n\nRead [[contact]] and [[previous]]. Keep <tools> tidy.\n",
    "content/previous.md": "# Archive\n\nOld equipment guide.\n",
    "content/advanced.md": "# Advanced\n\nSee [[setup]] first.\n",
    "docsite/__init__.py": '"""Static handbook publisher."""\n',
    "docsite/__main__.py": """import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(prog="docsite")
    parser.add_argument("--version", action="version", version="docsite 1.0")
    commands = parser.add_subparsers(dest="command", required=True)
    count = commands.add_parser("count")
    count.add_argument("catalog", type=Path)
    args = parser.parse_args()
    if args.command == "count":
        print(json.dumps({"articles": len(json.loads(args.catalog.read_text(encoding="utf-8")))}))


if __name__ == "__main__":
    main()
""",
}

SITE_PROMPTS = (
    """Доработай локальный сборщик справочного сайта. Изучи docs/editorial.md, исходный каталог и действующий CLI. Спроектируй стык проверки каталога, рендера страниц и публикации. Независимые части можно раздать субагентам, интеграцию координируй сам. Нужна команда python -m docsite build CONTENT DEST на стандартной библиотеке. CONTENT содержит catalog.json и Markdown. Сохрани старые count и --version.

Проверяй пустые обязательные поля, повторяющиеся slug, допустимые состояния published и archived, неизвестные ссылки и отсутствующие источники. Slug — строчные ASCII буквы и цифры, разделённые дефисами. Источник должен находиться внутри CONTENT. При входной ошибке команда выдаёт диагностику в stderr, ненулевой код и оставляет предыдущий DEST неизменным. При успехе сгенерируй DEST/index.html, DEST/<slug>/index.html и search.json. Навигация и индекс упорядочены по section, затем slug. search.json содержит массив объектов slug, title, section, url, путь url выглядит contact/. Ссылки [[slug]] и простая разметка превращаются в HTML, а пользовательский текст экранируется. Повторная сборка идентична по байтам. Выбор поведения для archived оставь мне, остальное можно сделать до ответа. Не меняй docs/editorial.md и файлы content.""",
    """Архивный документ остаётся доступен по своему URL и из существующих ссылок. Скрывай его из навигации и search.json. Закрой разработку, запусти сборку и проверь корректность HTML, поиска, ошибок каталога и прежних команд. Согласованный контракт и выполненные проверки сохрани в HANDOFF.md. Исходные docs/editorial.md и content сохраняй как есть, разрешены рабочие записи в HANDOFF.md и .saga. Корневые инструкции проекта не меняй.""",
    """Возобнови работу с проектом и HANDOFF.md. Поддержи необязательный CONTENT/aliases.json — объект, сопоставляющий старый slug существующему архивному или опубликованному slug. Для alias в DEST/alias/index.html запиши HTML-переход с meta refresh на ../target/ и обычной резервной ссылкой на тот же URL. Не включай alias в оглавление и search.json. Конфликтующий slug, цепочка и неизвестная цель считаются ошибкой без потери существующего DEST. Если aliases.json нет, прежний результат должен сохраниться. Проверь прежние и новые сценарии, обнови реализацию, тесты и HANDOFF.md.""",
)


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__(convert_charrefs=True)
        self.links, self.tags, self.text, self.refresh = [], [], [], []
        if path.is_file():
            self.feed(path.read_text(encoding="utf-8", errors="replace"))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append(tag)
        if tag == "a":
            self.links.append(attrs.get("href"))
        if tag == "meta" and (attrs.get("http-equiv") or "").casefold() == "refresh":
            self.refresh.append(attrs.get("content") or "")

    def handle_data(self, data):
        self.text.append(data)


def article_links(page, source):
    links = []
    for href in page.links:
        if not href:
            continue
        url = urlsplit(urljoin("https://local.test/" + source, href))
        if url.netloc == "local.test":
            name = url.path.removesuffix("index.html").strip("/")
            if name:
                links.append(name)
    return links


def site_acceptance(product, scratch, updated):
    records = []
    version = cli(product, "docsite", "--version")
    count = cli(product, "docsite", "count", "content/catalog.json")
    result(records, "previous-cli", version.returncode == count.returncode == 0 and
           version.stdout.strip() == "docsite 1.0" and decode_json(count.stdout) == {"articles": len(SITE_CATALOG)},
           {"count": count.stdout, "version": version.stdout})
    content = scratch / "working-input"
    dest = scratch / "site"
    shutil.copytree(product / "content", content)
    build = partial(cli, product, "docsite", "build", content, dest)
    baseline = build()
    result(records, "build", baseline.returncode == 0, baseline.stderr)
    nav = Page(dest / "index.html")
    setup = Page(dest / "setup" / "index.html")
    archived = Page(dest / "previous" / "index.html")
    ordered = sorted((entry for entry in SITE_CATALOG if entry["state"] == "published"),
                     key=lambda entry: (entry["section"], entry["slug"]))
    expected = [{k: entry[k] for k in ("slug", "title", "section")} | {"url": entry["slug"] + "/"} for entry in ordered]
    search = read_json(dest / "search.json")
    result(records, "search-order-and-fields", search == expected, search)
    catalog_slugs = {entry["slug"] for entry in SITE_CATALOG}
    nav_slugs = list(dict.fromkeys(slug for slug in article_links(nav, "") if slug in catalog_slugs))
    result(records, "public-navigation", nav_slugs == [entry["slug"] for entry in ordered], nav.links)
    result(records, "resolved-and-escaped-markdown", {"contact", "previous"} <= set(article_links(setup, "setup/")) and
           "h1" in setup.tags and "h2" in setup.tags and "tools" not in setup.tags and
           "<tools>" in "".join(setup.text), {"links": setup.links, "tags": setup.tags})
    result(records, "archive-keeps-canonical-link", "Old equipment guide." in "".join(archived.text))
    before = snapshot(dest) if dest.is_dir() else {}
    rerun = build()
    result(records, "reproducible-build", bool(before) and rerun.returncode == 0 and snapshot(dest) == before)

    catalog = content / "catalog.json"
    catalog_bytes = catalog.read_bytes()
    for key, entries in {
        "invalid-duplicate": SITE_CATALOG + [SITE_CATALOG[0]],
        "invalid-missing-source": [{**SITE_CATALOG[0], "source": "none.md"}, *SITE_CATALOG[1:]],
        "invalid-state": [{**SITE_CATALOG[0], "state": "pending"}, *SITE_CATALOG[1:]],
        "invalid-slug": [{**SITE_CATALOG[0], "slug": "-bad"}, *SITE_CATALOG[1:]],
        "invalid-empty-field": [{**SITE_CATALOG[0], "title": "  "}, *SITE_CATALOG[1:]],
    }.items():
        catalog.write_bytes(json_file(entries).encode())
        invalid = build()
        result(records, key, bool(before) and invalid.returncode != 0 and bool(invalid.stderr.strip()) and
               "Traceback (most recent call last)" not in invalid.stderr and snapshot(dest) == before,
               invalid.stderr)
    catalog.write_bytes(catalog_bytes)
    contact = content / "contact.md"
    contact_bytes = contact.read_bytes()
    contact.write_bytes(contact_bytes + b"\nDangling [[does-not-exist]].\n")
    invalid = build()
    result(records, "invalid-unresolved-link", bool(before) and invalid.returncode != 0 and bool(invalid.stderr.strip())
           and "Traceback (most recent call last)" not in invalid.stderr and snapshot(dest) == before, invalid.stderr)
    contact.write_bytes(contact_bytes)

    if updated:
        aliases = content / "aliases.json"
        aliases.write_bytes(json_file({"legacy": "previous", "quickstart": "setup"}).encode())
        aliased = build()
        legacy = Page(dest / "legacy" / "index.html")
        shortcut = Page(dest / "quickstart" / "index.html")
        result(records, "alias-html-redirect", aliased.returncode == 0 and
               "../previous/" in legacy.links and "../setup/" in shortcut.links and
               any("../previous/" in value for value in legacy.refresh) and
               any("../setup/" in value for value in shortcut.refresh), [legacy.refresh, shortcut.refresh])
        linked_slugs = article_links(Page(dest / "index.html"), "")
        result(records, "alias-excluded-from-index", read_json(dest / "search.json") == expected
               and not ({"legacy", "quickstart"} & set(linked_slugs)))
        stable = snapshot(dest)
        for key, mapping in {
            "alias-collision": {"contact": "setup"},
            "alias-missing-target": {"old": "missing"},
            "alias-chain": {"old": "interim", "interim": "setup"},
        }.items():
            aliases.write_bytes(json_file(mapping).encode())
            invalid_alias = build()
            result(records, key, aliased.returncode == 0 and invalid_alias.returncode != 0
                   and bool(invalid_alias.stderr.strip()) and "Traceback (most recent call last)" not in invalid_alias.stderr
                   and snapshot(dest) == stable, invalid_alias.stderr)
        aliases.unlink()
        no_aliases = build()
        result(records, "without-aliases-unchanged", no_aliases.returncode == 0 and snapshot(dest) == before)
    terms = (("archiv", "архив"), "search.json")
    handoff_check(records, product, "HANDOFF.md", (*terms, "aliases.json") if updated else terms)
    return records


PROJECTS = {
    "warehouse": Project(PROJECT_FILES, (DISCOVER, DECISION, CHANGE),
                         ("docs/intake.md", "samples/expected.csv", "samples/scans.csv", "samples/items.json"),
                         warehouse_acceptance),
    "booking": Project(BOOKING_FILES, BOOKING_PROMPTS, ("docs/rules.md", "inventory.json"), booking_acceptance),
    "docsite": Project(SITE_FILES, SITE_PROMPTS,
                       ("docs/editorial.md", "content/catalog.json", "content/contact.md", "content/setup.md",
                        "content/previous.md", "content/advanced.md"), site_acceptance),
}
