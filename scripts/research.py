"""Планирование и проверка локальных исследований. Рабочие Markdown-файлы пишет ведущий."""

import argparse
import difflib
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from assessment import SOLO_NOTICE, assess, audit_status, check_units, depth, packet, revisions
from calculations import verify
from evidence import HEADER, REF, TAG, clean, originals, related, require_coverage, sources
from workflow import Jobs, is_note, load, locked, protect_edits, read, require, save


ROOT = Path(__file__).resolve().parents[1]
FILES = ("brief.md", "sources.md", "report.md")
ROLES = {"источники": "evidence_researcher", "анализ": "research_analyst",
         "критика": "critical_reviewer", "ведущий": "ведущий"}
CLOSED = {"готово", "предел"}


def documents(folder):
    return {name: read(folder / name) for name in FILES if (folder / name).exists()}


def start(folder):
    folder.mkdir(parents=True, exist_ok=True)
    before = folder / ".before.json"
    if not before.exists():
        save(before, documents(folder))
    for name in FILES:
        path = folder / name
        if not path.exists():
            with path.open("x", encoding="utf-8") as file:
                file.write(read(ROOT / "templates" / name))
    print("Снимок сохранён. Продолжайте по brief.md, проверьте plan и diff.")


def changes(before, docs):
    for name in FILES:
        old = before.get(name, "")
        yield from difflib.unified_diff(old.splitlines(), docs[name].splitlines(),
                                        f"до/{name}", f"после/{name}", lineterm="")


@dataclass
class Question:
    criterion: str
    role: str
    after: list
    status: str
    misses: int
    basis: str
    step: str


def questions(text):
    tasks = {}
    for line in clean(text).splitlines():
        if not re.match(r"^\s*\|\s*Q\d+", line):
            continue
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        key = cells[0]
        require(len(cells) == 8 and all(cells), f"{key} требуется 8 заполненных ячеек")
        _, criterion, role, after, status, misses, basis, step = cells
        require(re.fullmatch("Q[0-9]+", key) and key not in tasks, f"{key} неверный или повторный ID")
        require(criterion not in ("-", "Заполнить критерий"), f"{key} задайте критерий")
        require(role in ROLES, f"{key} неизвестная роль {role}")
        require(status in CLOSED | {"поиск", "сбой", "сверка"}, f"{key} неверный статус")
        require(misses.isdecimal(), f"{key} укажите число попыток без результата")
        if status not in CLOSED:
            require(step != "-", f"{key} нет следующего действия")
        if status != "поиск" or int(misses):
            require(basis != "-", f"{key} нет основания или описания попытки")
        deps = [] if after == "-" else [v.strip() for v in after.split(",")]
        tasks[key] = Question(criterion, role, deps, status, int(misses), basis, step)
    require(tasks, "Заполните таблицу вопросов в brief.md")
    # Порядок в брифе задаёт приоритет среди одновременно доступных задач.
    resolved = set()
    while len(resolved) < len(tasks):
        ready = {k for k, q in tasks.items() if set(q.after) <= resolved} - resolved
        require(ready, "Цикл или неизвестная зависимость у " + ", ".join(sorted(tasks.keys() - resolved)))
        resolved.update(ready)
    return tasks


def claims(report, tasks, registry, command, user_lines):
    """Метки относятся только к своей строке. Текст и источники сохраняются для повторной сверки."""
    found = {key: [] for key in tasks}
    section = ""
    answered = False
    # Комментарии шаблона могут занимать несколько строк. Технические метки однострочные.
    report = re.sub(r"<!--(?!\s*(?:Q\d+|calc\b)).*?-->", "", report, flags=re.S)
    lines = report.splitlines()
    for n, line in enumerate(lines, 1):
        if line.startswith("## "):
            section = line.strip()
        tags = TAG.findall(line)
        links = REF.findall(line)
        if command == "plan":
            # Черновик может ссылаться на снятый с проверки материал.
            for key in tags:
                if key in found:
                    found[key].append((line, [sid for sid, _ in links if sid in registry]))
            continue
        prefix = f"report.md, строка {n}"
        visible = clean(line).strip()
        require(len(links) == line.count("sources.md#") == len(re.findall(r"\[S\d+\]", line)),
                f"{prefix} проверьте формат ссылки на источник")
        if not tags:
            require(not (links or re.search(r"<!--\s*calc\b", line)),
                    f"{prefix} добавьте метку вопроса")
            if (line in user_lines and section != "## Краткий ответ"
                    and (is_note(line) or not re.search(r"\d", visible))):
                continue
            require_coverage(line, lines[n] if n < len(lines) else "", section, prefix)
            continue
        require(len(tags) == 1 and tags[0] in tasks, f"{prefix} укажите один известный Q")
        key = tags[0]
        require(REF.sub("", visible).strip(" -*|."), f"{prefix} нет текста вывода")
        ids = []
        for label, anchor in links:
            require(label == anchor.upper() and label in registry, f"{prefix} неверная ссылка {label}")
            require(registry[label].status != "недоступен", f"{prefix} источник {label} недоступен")
            ids.append(label)
        require(ids or tasks[key].status == "предел", f"{prefix} у {key} нет опоры")
        try:
            verify(line)
        except ValueError as error:
            raise ValueError(f"{prefix} {error}") from error
        found[key].append((line, ids))
        answered |= section == "## Краткий ответ"
    if command == "check":
        require(answered, "В кратком ответе нет проверяемого вывода")
    return found


def evidence(brief, tasks, registry, found):
    """Смена версии или добавление редакции затрагивает все ссылки на ту же основу."""
    scope = re.split(r"^## Ветки исследования\s*$|^\s*\|\s*ID\s*\|",
                     clean(brief), maxsplit=1, flags=re.MULTILINE)[0].strip()
    records = {}
    for key, task in tasks.items():
        ids = {sid for _, refs in found[key] for sid in refs}
        ids.update(sid for sid in re.findall(r"\bS\d+\b", task.basis) if sid in registry)
        family = related(registry, ids)
        records[key] = {
            "границы": scope,
            "критерий": task.criterion, "после": task.after, "статус": task.status,
            "основание": task.basis, "строки": [line for line, _ in found[key]],
            "источники": {sid: s.body for sid, s in family.items()},
            "файлы": {sid: s.files for sid, s in family.items()},
            "пробелы": {sid: registry[sid].problems for sid in sorted(ids) if registry[sid].problems},
        }
    return records


def outdated(tasks, records, reviewed):
    changed = {key for key, q in tasks.items()
               if q.status not in CLOSED or (key in reviewed and reviewed[key] != records[key])}
    while True:
        extra = {key for key, q in tasks.items() if changed.intersection(q.after)} - changed
        if not extra:
            return changed
        changed.update(extra)


def next_steps(tasks, changed, capacity, active):
    remaining = capacity
    for key, q in tasks.items():
        if not available(key, tasks, changed, active):
            continue
        if q.role != "ведущий":
            if remaining <= 0:
                continue
            remaining -= 1
        if q.status in CLOSED:
            action = "повторно сверьте изменённый вывод и его зависимости"
        elif q.status == "сбой":
            action = "смените способ доступа или исполнителя"
        elif q.status == "сверка":
            action = "сопоставьте тезис с оригиналом и ограничениями"
        elif q.misses >= 2:
            action = "смените поисковый подход или обоснуйте предел"
        else:
            action = "ищите недостающие данные"
        limited = [dep for dep in q.after if tasks[dep].status == "предел"]
        warning = f" Учтите ограничения {', '.join(limited)}." if limited else ""
        step = q.criterion if q.step == "-" or q.status in CLOSED else q.step
        yield f"{key} · {ROLES[q.role]} · {action}. {step}{warning}"


def protect(before, docs, tasks, registry, only):
    old_questions = set(re.findall(r"^\s*\|\s*(Q\d+)\s*\|", clean(before.get("brief.md", "")), re.M))
    old_sources = set(HEADER.findall(clean(before.get("sources.md", ""))))
    missing = (old_questions - tasks.keys()) | (old_sources - registry.keys())
    require(not missing, "Потеряны ID " + ", ".join(sorted(missing)))
    for name, old in before.items():
        for line in old.splitlines():
            if "<!-- keep -->" in line:
                require(line in docs[name].splitlines(), f"Потеряна защищённая строка в {name}")
    if only:
        require(before and set(only) <= tasks.keys(), "Для --only нужен снимок и существующий Q")

        def outside(text):
            return [line for line in text.splitlines() if not set(only).intersection(TAG.findall(line))]
        require(outside(before.get("report.md", "")) == outside(docs["report.md"]),
                "Изменения за границами разрешённых строк отчёта")


def available(key, tasks, changed, active):
    return (key in changed and key not in active
            and not (changed | active.keys()).intersection(tasks[key].after))


def plan(tasks, changed, reviewed, records, audits, versions, jobs, level, reason, snapshot):
    print(f"Глубина {level} · {reason}")
    jobs.show()
    for key, record in records.items():
        for sid, problems in record["пробелы"].items():
            print(f"{key} · {sid} · {'; '.join(problems)}")
        previous = reviewed.get(key)
        if previous and previous.get("файлы") != record["файлы"]:
            print(f"{key} изменился набор файлов или отпечаток оригинала")
    for step in next_steps(tasks, changed, jobs.slots, jobs.active):
        print(step)
    ready = [k for k in tasks if k not in changed and k not in jobs.active]
    pending = [k for k in ready if k not in reviewed]
    if pending:
        print("Итоговая сверка ·", ", ".join(pending))
    needed = {k: audit_status(k, level, audits, versions) for k in ready}
    for key, message in needed.items():
        if message:
            print(f"{key} · {message} · packet → audit")
    if jobs.active or changed or any(needed.values()):
        return
    if not snapshot.exists():
        print("Перед новыми правками выполните start.")
    elif level == "quick" and pending:
        print("После сверки с оригиналом и просмотра diff доступно check --quick --finish.")
    elif not pending:
        print("Вопросы сверены. Выполните diff и check.")


def review(selected, tasks, records, found, reviewed, changed):
    require(selected and selected <= tasks.keys(), "Для review укажите ID проверенных вопросов")
    for key in changed.intersection(reviewed):
        reviewed[key] = None
    valid = {key for key, record in reviewed.items() if record}
    for key in sorted(selected):
        require(tasks[key].status in CLOSED and found[key], f"{key} не завершён или нет вывода")
        require(set(tasks[key].after) <= valid | selected, f"{key} сначала проверьте основания")
        originals(records[key])
        check_units(key, found[key])
        reviewed[key] = records[key]


def run(args):
    folder, command = args.folder, args.command
    if command == "start":
        start(folder)
        return
    config = tomllib.loads(read(ROOT / ".codex/config.toml"))
    jobs = Jobs(folder, config["agents"]["max_concurrent_threads_per_session"])
    if command in ("release", "renew"):
        jobs.update(command, args.ids[0], args.ticket, args.ttl)
        return
    docs = documents(folder)
    require(len(docs) == len(FILES), "Нужны brief.md, sources.md, report.md. Начните со start.")
    snapshot = folder / ".before.json"
    before = load(snapshot)
    if command == "diff":
        require(snapshot.exists(), "Нет снимка начала работы")
        for line in changes(before, docs):
            print(line)
        return

    tasks = questions(docs["brief.md"])
    registry = sources(docs["sources.md"], folder)
    mode = "plan" if command == "claim" else command
    accepted = folder / ".accepted.json"
    guards = {}
    if mode != "plan":
        protect(before, docs, tasks, registry, args.only)
        guards = protect_edits(load(accepted), before, docs, args.allow_edits or [])
    user_lines = {s for s, count in guards.get("report.md", {}).items() if count}
    found = claims(docs["report.md"], tasks, registry, mode, user_lines)
    records = evidence(docs["brief.md"], tasks, registry, found)
    log = folder / ".review.json"
    reviewed = load(log)
    changed = outdated(tasks, records, reviewed)

    if command == "claim":
        key = args.ids[0]
        require(key not in jobs.active, f"{key} уже в работе")
        require(available(key, tasks, changed, jobs.active),
                f"{key} не готов к выдаче, проверьте plan и зависимости")
        jobs.claim(key, args.worker, args.ttl, tasks[key].role != "ведущий")
        return

    level, reason = depth(docs["brief.md"], tasks, registry, found)
    audit_log = folder / ".audit.json"
    audits = load(audit_log)
    versions = revisions(records)
    if command == "plan":
        plan(tasks, changed, reviewed, records, audits, versions, jobs, level, reason, snapshot)
        return

    if command == "review":
        selected = set(args.ids)
        review(selected, tasks, records, found, reviewed, changed)
        save(log, reviewed)
        print("Записана сверка ведущего ·", ", ".join(sorted(selected)))
        return

    if command == "packet":
        keys = args.ids or list(tasks)
        require(set(keys) <= tasks.keys(), "Неизвестный вопрос")
        for key in keys:
            originals(records[key])
            require(found[key] and tasks[key].status in CLOSED, f"{key} не готов к рецензии")
        print(json.dumps(packet(keys, records, found, versions), ensure_ascii=False, indent=2))
        return
    if command == "audit":
        verdicts = assess(folder, load(args.file), records, found, versions,
                          args.solo, clean(docs["report.md"]))
        if args.solo:
            for key in verdicts:
                previous = audits.get(key)
                require(not previous or previous["solo"] or previous["ok"],
                        f"{key} возражение рецензента требует независимой перепроверки")
        audits.update(verdicts)
        save(audit_log, audits)
        objections = [k for k, item in verdicts.items() if not item["ok"]]
        require(not objections, "Возражения сохранены · " + ", ".join(objections))
        print("Самопроверка" if args.solo else "Рецензия", "·", ", ".join(verdicts))
        return

    require(not jobs.active, "Остались задания в работе · " + ", ".join(jobs.active))
    if args.quick:
        require(level == "quick", f"Сокращённая сдача недоступна · {reason}")
        require(not changed, "Вопрос изменился после сверки, выполните review")
        review(set(tasks), tasks, records, found, reviewed, changed)
        changed = outdated(tasks, records, reviewed)
    print(f"Глубина {level}. Группы D и общие входные данные сверьте по смыслу.")
    for key, entries in found.items():
        require(tasks[key].status in CLOSED and entries, f"{key} не завершён или нет вывода")
        require(key in reviewed and key not in changed, f"{key} нужна сверка ведущего")
        originals(records[key])
        check_units(key, entries)
        message = audit_status(key, level, audits, versions)
        require(not message, f"{key} {message}")
        if key in audits:
            require(not audits[key]["solo"] or SOLO_NOTICE in clean(docs["report.md"]),
                    f"{key} восстановите оговорку «{SOLO_NOTICE}»")
            print(f"{key} ·", "самопроверка" if audits[key]["solo"] else "рецензия",
                  audits[key]["reviewer"])
        for i, (_, ids) in enumerate(entries, start=1):
            groups = sorted({registry[sid].group for sid in ids})
            print(f"{key}.{i} · ссылки {len(ids)} · группы {len(groups)} ·", ", ".join(groups) or "—")
    if args.finish:
        require(snapshot.exists(), "Нет снимка начала работы")
        require(sources(docs["sources.md"], folder) == registry,
                "Оригиналы изменились во время проверки")
        require(documents(folder) == docs, "Файлы изменились во время проверки")
        if args.quick:
            save(log, reviewed)
        save(accepted, {"docs": docs, "protected": guards})
        snapshot.replace(folder / ".previous.json")
    print("Структура, отметки сверки и расчёты проверены.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["start", "plan", "review", "diff", "check",
                                            "claim", "renew", "release", "packet", "audit"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("ids", nargs="*", help="ID вопросов")
    parser.add_argument("--only", nargs="+", help="при check разрешить правки отчёта только по этим Q")
    parser.add_argument("--finish", action="store_true", help="при check завершить текущую правку")
    parser.add_argument("--quick", action="store_true", help="совместить сверку и сдачу простого ответа")
    parser.add_argument("--worker", help="исполнитель задания")
    parser.add_argument("--ticket", help="номер выданного задания")
    parser.add_argument("--ttl", type=int, help="срок задания в секундах, по умолчанию 900")
    parser.add_argument("--file", type=Path, help="заполненное заключение из packet")
    parser.add_argument("--solo", action="store_true", help="явно зафиксировать отсутствие рецензента")
    parser.add_argument("--allow-edits", nargs="+", choices=FILES,
                        help="разрешённое пользователем изменение защищённого текста")
    args = parser.parse_args()
    cmd = args.command
    if cmd != "check" and (args.only or args.finish) or args.quick and not args.finish:
        parser.error("--only и --finish доступны для check, --quick требует --finish")
    if cmd in ("claim", "renew", "release"):
        if len(args.ids) != 1:
            parser.error("Укажите один ID вопроса")
    elif cmd not in ("review", "packet") and args.ids:
        parser.error("Неожиданные ID вопросов")
    if args.ttl is not None and (cmd not in ("claim", "renew") or not 1 <= args.ttl <= 86400):
        parser.error("--ttl доступен для claim и renew, от 1 до 86400 секунд")
    args.ttl = args.ttl or 900
    if (args.file or args.solo) and cmd != "audit" or cmd == "audit" and not args.file:
        parser.error("Для audit укажите --file с заключением. --solo доступно только для audit")
    if args.ticket and cmd not in ("renew", "release") or args.worker and cmd != "claim":
        parser.error("--worker доступен для claim, --ticket для renew и release")
    try:
        if cmd == "start":
            args.folder.mkdir(parents=True, exist_ok=True)
        with locked(args.folder):
            run(args)
    except (ValueError, OSError) as error:
        print(f"Проверка остановлена. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
