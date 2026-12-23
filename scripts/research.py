"""Планирование и проверка локальных исследований. Рабочие Markdown-файлы пишет ведущий."""

import argparse
import difflib
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from calculations import verify


ROOT = Path(__file__).resolve().parents[1]
FILES = ("brief.md", "sources.md", "report.md")
ROLES = {"источники": "evidence_researcher", "анализ": "research_analyst",
         "критика": "critical_reviewer", "ведущий": "ведущий"}
CLOSED = {"готово", "предел"}
REF = re.compile(r"\[(S\d+)\]\(sources\.md#(s\d+)\)")
TAG = re.compile(r"<!--\s*(Q\d+)\s*-->")
HEADER = re.compile(r"^## (S\d+)\s*$", re.MULTILINE)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return path.read_text(encoding="utf-8")


def load(path):
    return json.loads(read(path)) if path.exists() else {}


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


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


def clean(text):
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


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


@dataclass
class Source:
    group: str
    status: str
    body: str


def sources(text):
    result = {}
    parts = HEADER.split(clean(text))
    for key, block in zip(parts[1::2], parts[2::2]):
        require(key not in result, f"Повтор источника {key}")
        body = block.strip()
        info, _, description = body.partition("\n")
        fields = [v.strip() for v in info.split("|")]
        require(len(fields) == 4 and all(v and v != "-" for v in fields),
                f"{key} укажите группу, версию, доступ и место")
        group, _, status, _ = fields
        require(re.fullmatch(r"D\d+", group), f"{key} нужна группа D с номером")
        require(status in ("проверен", "частично", "недоступен"), f"{key} неверный статус доступа")
        require(description.strip(), f"{key} добавьте ссылку или путь и описание")
        result[key] = Source(group, status, body)
    return result


def claims(report, tasks, registry, command):
    """Метки относятся только к своей строке. Текст и источники сохраняются для повторной сверки."""
    found = {key: [] for key in tasks}
    summary = False
    answered = False
    # Комментарии шаблона могут занимать несколько строк. Технические метки однострочные.
    report = re.sub(r"<!--(?!\s*(?:Q\d+|calc\b)).*?-->", "", report, flags=re.S)
    for n, line in enumerate(report.splitlines(), 1):
        if line.startswith("## "):
            summary = line.strip() == "## Краткий ответ"
        tags = TAG.findall(line)
        links = REF.findall(line)
        if command == "plan":
            # Черновик может ссылаться на снятый с проверки материал.
            for key in tags:
                if key in found:
                    found[key].append((line, [sid for sid, _ in links if sid in registry]))
            continue
        if not tags and command == "review":
            continue
        prefix = f"report.md, строка {n}"
        visible = clean(line).strip()
        require(len(links) == line.count("sources.md#") == len(re.findall(r"\[S\d+\]", line)),
                f"{prefix} проверьте формат ссылки на источник")
        if not tags:
            require(not (links or re.search(r"<!--\s*calc\b", line) or
                         (summary and visible and not line.startswith("#"))),
                    f"{prefix} добавьте метку вопроса")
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
        answered |= summary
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
        groups = {registry[sid].group for sid in ids}
        records[key] = {
            "границы": scope,
            "критерий": task.criterion, "после": task.after, "статус": task.status,
            "основание": task.basis, "строки": [line for line, _ in found[key]],
            "источники": {sid: s.body for sid, s in registry.items() if s.group in groups},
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


def next_steps(tasks, changed, capacity):
    remaining = capacity
    for key, q in tasks.items():
        if key not in changed or changed.intersection(q.after):
            continue
        if q.role != "ведущий":
            if remaining == 0:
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


def run(args):
    folder = args.folder
    command = args.command
    if command == "start":
        start(folder)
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
    registry = sources(docs["sources.md"])
    found = claims(docs["report.md"], tasks, registry, command)
    records = evidence(docs["brief.md"], tasks, registry, found)
    log = folder / ".review.json"
    reviewed = load(log)
    changed = outdated(tasks, records, reviewed)

    if command == "plan":
        config = tomllib.loads(read(ROOT / ".codex/config.toml"))
        capacity = config["agents"]["max_concurrent_threads_per_session"]
        for step in next_steps(tasks, changed, capacity):
            print(step)
        pending = [k for k in tasks if k not in changed and k not in reviewed]
        if pending:
            print("Итоговая сверка ·", ", ".join(pending))
        if not changed and not pending:
            if snapshot.exists():
                print("Вопросы сверены. Выполните diff и check.")
            else:
                print("Вопросы сверены. Перед новыми правками выполните start.")
        return

    protect(before, docs, tasks, registry, args.only)
    if command == "review":
        selected = set(args.ids)
        require(selected and selected <= tasks.keys(), "Для review укажите ID проверенных вопросов")
        # Запоминаем зависимые вопросы как непроверенные даже после принятия новой версии основания.
        for key in changed.intersection(reviewed):
            reviewed[key] = None
        valid = {key for key, record in reviewed.items() if record}
        for key in selected:
            require(tasks[key].status in CLOSED and found[key], f"{key} не завершён или нет вывода")
            require(set(tasks[key].after) <= valid | selected, f"{key} сначала проверьте основания")
            reviewed[key] = records[key]
        save(log, reviewed)
        print("Записана сверка ведущего ·", ", ".join(sorted(selected)))
        return

    print("Группы процитированных материалов. Независимость подтверждений оцените по смыслу.")
    for key, entries in found.items():
        require(tasks[key].status in CLOSED and entries, f"{key} не завершён или нет вывода")
        require(key in reviewed and key not in changed, f"{key} нужна сверка ведущего")
        for i, (_, ids) in enumerate(entries, start=1):
            groups = sorted({registry[sid].group for sid in ids})
            print(f"{key}.{i} · ссылки {len(ids)} · группы {len(groups)} ·", ", ".join(groups) or "—")
    if args.finish:
        require(snapshot.exists(), "Нет снимка начала работы")
        require(documents(folder) == docs, "Файлы изменились во время проверки")
        snapshot.replace(folder / ".previous.json")
    print("Структура, отметки сверки и расчёты проверены.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["start", "plan", "review", "diff", "check"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("ids", nargs="*", help="проверенные ведущим вопросы для review")
    parser.add_argument("--only", nargs="+", help="при check разрешить правки отчёта только по этим Q")
    parser.add_argument("--finish", action="store_true", help="при check завершить текущую правку")
    args = parser.parse_args()
    if args.command != "check" and (args.only or args.finish):
        parser.error("--only и --finish доступны для check")
    if args.command != "review" and args.ids:
        parser.error("ID указываются для review")
    try:
        run(args)
    except (ValueError, OSError) as error:
        print(f"Проверка остановлена. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
