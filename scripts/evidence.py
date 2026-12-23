"""Отпечатки оригиналов, общие исходные данные и охват текста отчёта."""

from dataclasses import dataclass, field
import hashlib
import re
from urllib.parse import unquote, urlsplit

from workflow import is_note, require


LINK = re.compile(r"\[[^\]\n]*\]\((<[^>\n]+>|(?:[^()\n]|\([^()\n]*\))+)\)")
HEADER = re.compile(r"^## (S\d+)\s*$", re.MULTILINE)
REF = re.compile(r"\[(S\d+)\]\(sources\.md#(s\d+)\)")
TAG = re.compile(r"<!--\s*(Q\d+)\s*-->")


def clean(text):
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


@dataclass
class Source:
    group: str
    status: str
    body: str
    files: dict = field(default_factory=dict)
    problems: list = field(default_factory=list)
    origins: set = field(default_factory=set)


def fingerprint(path, cache):
    if path not in cache:
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError("файл отсутствует или пуст")
        with path.open("rb") as stream:
            cache[path] = hashlib.file_digest(stream, "sha256").hexdigest()
    return cache[path]


def inspect_files(folder, description, item, cache):
    # Открываем только файлы области исследования. Внешние URL сами по себе
    # не свидетельствуют о том, какое содержимое видел исследователь.
    root = folder.parent.parent if folder.parent.name == "research" else folder
    for target in LINK.findall(description):
        url = urlsplit(target.strip("<>"))
        if url.scheme in ("http", "https"):
            item.origins.add(("url", url._replace(fragment="").geturl()))
            continue
        if not url.path or url.netloc or url.scheme not in ("", "file"):
            continue
        name = unquote(url.path)
        try:
            path = (folder / name).resolve()
            require(path.is_relative_to(root), "путь за пределами проекта")
            if path.is_dir() and name.endswith("/"):
                continue
            digest = fingerprint(path, cache)
        except (ValueError, OSError, RuntimeError) as error:
            item.problems.append(f"{name} · {error}")
            continue
        item.files[name] = digest
        item.origins.add(("sha256", digest))
    if not item.files and not item.problems:
        item.problems.append("добавьте ссылку на локальный оригинал или сохранённый фрагмент")


def sources(text, folder):
    result = {}
    cache = {}
    folder = folder.resolve()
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
        item = Source(group, status, body)
        item.origins.add(("group", group))
        for line in re.findall(r"^origin\s*=\s*(.+)$", description, re.M):
            item.origins.update(("data", v.strip()) for v in line.split(",") if v.strip())
        if status != "недоступен":
            inspect_files(folder, description, item, cache)
        result[key] = item
    return result


def related(registry, ids):
    """Включаем обновления D и пересечения исходных рядов у разных продуктов."""
    origins = {origin for sid in ids for origin in registry[sid].origins}
    return {sid: s for sid, s in registry.items() if origins.intersection(s.origins)}


def originals(record):
    for sid, problems in record["пробелы"].items():
        require(not problems, f"{sid} проверьте оригинал · {', '.join(problems)}")


def require_coverage(line, following, section, prefix):
    """Каждая содержательная строка требует опоры, в том числе за пределами резюме."""
    text = clean(line).strip()
    if not text:
        return
    if re.match(r"^#{1,6}\s+", text):
        # Именованные разделы и годы в заголовке допустимы, числовые
        # выводы в заголовках подчиняются тем же правилам, что и в тексте.
        if not re.search(r"\d\s*(?:%|°|тыс|млн|млрд|п\.п\.|руб)|[+−]\d", text, re.I):
            return
    elif section != "## Краткий ответ":
        if is_note(text) and not re.search(r"\d", text):
            return
        targets = LINK.findall(text)
        if (targets and (section == "## Материалы исследования"
                         or set(targets) <= {"brief.md", "sources.md"})
                and not LINK.sub("", text).strip(" -*·,и")):
            return
        if text.startswith("|"):
            separator = r"\|(?:\s*:?-{3,}:?\s*\|)+"
            if re.fullmatch(separator, text) or re.fullmatch(separator, following.strip()):
                return
    raise ValueError(f"{prefix} добавьте метку вопроса и источник")
