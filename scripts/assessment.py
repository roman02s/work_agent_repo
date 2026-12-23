"""Выбор глубины и проверка независимого заключения по конкретной версии текста."""

from decimal import Decimal
import hashlib
import json
import re

from calculations import CALC, plain
from evidence import clean
from workflow import read, require


RISK = re.compile(
    r"противореч|расхождени|оспарива|высок\w* риск|причинн\w* (связ|эффект)|"
    r"диагноз|дозировк|лечени[ея]|инвестиционн|юридическ|безопасност", re.I)
SOLO_NOTICE = "Независимая рецензия недоступна"
UNITS = re.compile(r"(?<![\d.,])([+-]?\d+(?:[.,]\d+)?)\s*"
                   r"(тыс|млн|млрд|п\.\s*п\.?|%)(?![а-яa-z])", re.I)


def depth(brief, tasks, registry, found):
    requests = re.findall(r"<!--\s*depth:\s*(\w+)\s*-->", brief)
    require(len(requests) <= 1 and set(requests) <= {"auto", "standard", "deep"},
            "Допустима одна метка depth со значением auto, standard или deep")
    if "deep" in requests:
        return "deep", "явно запрошена независимая рецензия"
    if len(tasks) >= 4:
        return "deep", "четыре и более вопроса"
    if RISK.search(clean(brief)):
        return "deep", "признаки риска или противоречия в брифе"
    if "standard" not in requests and len(tasks) == len(registry) == 1:
        question = next(iter(tasks.values()))
        source = next(iter(registry.values()))
        lines = next(iter(found.values()))
        if (question.status == "готово" and not question.misses and not question.after
                and source.status == "проверен" and not source.problems
                and 0 < len(lines) <= 2 and not any(CALC.search(s) for s, _ in lines)):
            return "quick", "один прямой ответ по проверенному документу"
    return "standard", "обычная сверка с проверкой расчётов и зависимостей"


def quantities(text):
    for amount, unit in UNITS.findall(plain(text)):
        sign = amount[0] if amount.startswith(("-", "+")) else None
        unit = "п.п." if unit.lower().startswith("п") else unit.lower()
        yield Decimal(amount.replace(",", ".")).copy_abs(), unit, sign


def check_units(key, entries, quotes=(), derived=()):
    """Сравниваем только явно обозначенные масштабы и проценты одной величины."""
    reference = {}
    signs = {}
    for text in [*quotes, *derived, *(s for s, _ in entries if CALC.search(s))]:
        for value, unit, sign in quantities(text):
            reference.setdefault(value, set()).add(unit)
            if sign:
                signs.setdefault((value, unit), set()).add(sign)
    # В таблицах число и заголовок с единицей часто разделены.
    numbers = {Decimal(n.replace(",", ".")).copy_abs() for text in quotes
               for n in re.findall(r"\d+(?:[.,]\d+)?", plain(text))}
    for line, _ in entries:
        for value, unit, sign in quantities(line):
            expected = signs.get((value, unit))
            require(not (sign and expected) or sign in expected,
                    f"{key} проверьте знак изменения {sign}{value} {unit}")
            family = {"%", "п.п."} if unit in ("%", "п.п.") else {"тыс", "млн", "млрд"}
            supported = reference.get(value, set()) & family
            require(not supported or unit in supported,
                    f"{key} проверьте единицу для {value} · {unit} расходится с опорой {sorted(supported)}")
            if quotes and not CALC.search(line) and not supported:
                require(value in numbers,
                        f"{key} величина {value} не найдена в цитатах или расчётах")


def revisions(records):
    """Привязываем рецензию также ко всем основаниям зависимого вывода."""
    versions = {}

    def visit(key):
        if key not in versions:
            record = records[key]
            deps = {d: visit(d) for d in record["после"]}
            data = json.dumps([record, deps], ensure_ascii=False, sort_keys=True)
            versions[key] = hashlib.sha256(data.encode()).hexdigest()
        return versions[key]

    for key in records:
        visit(key)
    return versions


def packet(keys, records, found, versions):
    result = {"reviewer": "", "questions": {}}
    for key in keys:
        record = records[key]
        claims = []
        for line, ids in found[key]:
            claims.append({
                "claim": clean(line).strip(), "calculations": [m[0] for m in CALC.finditer(line)],
                "verdict": "", "context": "",
                "evidence": {sid: {"file": "", "quote": ""} for sid in ids},
            })
        result["questions"][key] = {
            "revision": versions[key], "criterion": record["критерий"],
            "status": record["статус"], "dependencies": record["после"],
            "scope": record["границы"], "sources": record["источники"],
            "files": record["файлы"], "claims": claims, "counterargument": "",
        }
    return result


def detail(text, message):
    require(isinstance(text, str) and text.strip() not in ("", "-", "..."), message)


def quote_for(folder, record, sid, item):
    require(isinstance(item, dict), f"{sid} укажите файл и цитату")
    path = item.get("file")
    quote = item.get("quote")
    require(isinstance(path, str) and path in record["файлы"][sid],
            f"{sid} нужен путь из files этого источника")
    detail(quote, f"{sid} приведите точную цитату")
    try:
        text = read(folder / path)
    except UnicodeError as error:
        raise ValueError(f"{sid} добавьте текстовое извлечение UTF-8 рядом с оригиналом") from error
    require(" ".join(quote.split()) in " ".join(text.split()),
            f"{sid} цитата не найдена в {path}")
    return quote


def assess(folder, payload, records, found, versions, solo, report):
    require(isinstance(payload, dict), "Ожидается заполненное заключение JSON")
    reviewer = payload.get("reviewer")
    detail(reviewer, "Укажите исполнителя рецензии")
    if solo:
        require(reviewer == "ведущий" and SOLO_NOTICE in report,
                f"Для --solo нужны автор «ведущий» и видимая оговорка «{SOLO_NOTICE}»")
    else:
        require(reviewer.strip().lower() not in ("ведущий", "lead", "автор", "self"),
                "Нужен отдельный рецензент или явно обозначенная проверка --solo")
    selected = payload.get("questions")
    require(isinstance(selected, dict) and selected and selected.keys() <= records.keys(),
            "Укажите вопросы из packet")
    decisions = {}
    for key, entry in selected.items():
        require(isinstance(entry, dict) and entry.get("revision") == versions[key],
                f"{key} версия изменилась, заново запросите packet")
        original = packet([key], records, found, versions)["questions"][key]
        for field in ("criterion", "status", "dependencies", "scope", "sources", "files"):
            require(entry.get(field) == original[field], f"{key} изменено поле {field} из packet")
        detail(entry.get("counterargument"), f"{key} разберите сильнейшее возражение")
        responses = entry.get("claims")
        require(isinstance(responses, list) and len(responses) == len(found[key]) > 0,
                f"{key} нужна проверка каждого тезиса")
        ok = True
        derived = [f"{number} {unit}" for line, _ in found[key]
                   for _, number, unit in CALC.findall(line)]
        for index, (response, (line, ids)) in enumerate(zip(responses, found[key]), 1):
            prefix = f"{key}.{index}"
            require(isinstance(response, dict) and all(
                    response.get(k) == original["claims"][index-1][k] for k in ("claim", "calculations")),
                    f"{prefix} текст изменён")
            verdict = response.get("verdict")
            require(verdict in ("подтверждено", "возражение", "предел"), f"{prefix} нужен вердикт")
            detail(response.get("context"), f"{prefix} проверьте контекст и единицы")
            if verdict == "возражение":
                ok = False
                continue
            limited = records[key]["статус"] == "предел"
            require((verdict == "предел") == limited, f"{prefix} вердикт расходится со статусом")
            evidence = response.get("evidence")
            require(isinstance(evidence, dict) and set(ids) == set(evidence),
                    f"{prefix} сверьте каждый указанный источник")
            quotes = [quote_for(folder, records[key], sid, evidence[sid]) for sid in ids]
            check_units(prefix, [(line, ids)], quotes, derived)
        decisions[key] = {"revision": versions[key], "reviewer": reviewer, "solo": solo,
                          "ok": ok, "response": entry}
    return decisions


def audit_status(key, depth_name, audits, versions):
    item = audits.get(key)
    if not item:
        return "нужна независимая рецензия" if depth_name == "deep" else ""
    if not item["ok"]:
        return "есть возражение, исправьте вывод и повторите рецензию"
    if item["revision"] != versions[key]:
        return "рецензия устарела, повторите по новому packet"
    return ""
