"""Локальная координация запусков и защита изменений между сессиями."""

from collections import Counter
import contextlib
import json
import os
import re
import time
import uuid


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


@contextlib.contextmanager
def locked(folder):
    # Все модификации служебных файлов проходят под одной блокировкой.
    # При завершении процесса ОС закрывает файл и освобождает блокировку.
    with (folder / ".research.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def counts(text):
    return Counter(line for line in text.splitlines() if line.strip())


def protect_edits(accepted, before, docs, allow):
    """Сохраняем изменения числа вхождений, включая удаления и дубли строк."""
    guards = accepted.get("protected", {})
    for name, old in before.items():
        guard = guards.setdefault(name, {})
        original = counts(old)
        if name in accepted.get("docs", {}):
            prior = counts(accepted["docs"][name])
            for line in prior.keys() | original.keys():
                if prior[line] != original[line]:
                    guard[line] = original[line]
        elif name == "report.md":
            # У старых исследований ещё нет контрольной версии.
            for line, count in original.items():
                if is_note(line):
                    guard[line] = count
        current = counts(docs[name])
        for line, expected in list(guard.items()):
            if current[line] != expected:
                require(name in allow,
                        f"Изменена пользовательская правка в {name} · {line[:160]}. "
                        "Сверьте diff и восстановите текст пользователя.")
                del guard[line]
    return guards


def is_note(line):
    return bool(re.match(r"^\s*Заметка (читателя|редактора|пользователя)(?:[.:]|$)", line))


class Jobs:
    """Резервирование действует до явной сдачи или истечения срока."""

    def __init__(self, folder, capacity):
        self.path = folder / ".jobs.json"
        self.capacity = capacity
        self.now = time.time()
        jobs = load(self.path)
        self.active = {k: v for k, v in jobs.items() if v["until"] > self.now}
        self.expired = jobs.keys() - self.active.keys()

    @property
    def slots(self):
        return self.capacity - sum(job["slot"] for job in self.active.values())

    def show(self):
        for key, job in self.active.items():
            left = int(job["until"] - self.now)
            print(f"В работе {key} у {job['worker']}, осталось {left} с")
        for key in sorted(self.expired):
            print(f"Истёк срок {key}. Проверьте прежнего исполнителя перед повторной выдачей.")

    def claim(self, key, worker, ttl, slot):
        require(worker and worker.strip(), "Укажите исполнителя через --worker")
        require(key not in self.active, f"{key} уже в работе")
        require(not slot or self.slots > 0, "Нет свободных мест")
        ticket = uuid.uuid4().hex
        self.active[key] = dict(worker=worker, ticket=ticket, until=self.now + ttl, slot=slot)
        save(self.path, self.active)
        print(f"{key} · {worker} · {ttl} с · --ticket {ticket}")

    def update(self, action, key, ticket, ttl):
        job = self.active.get(key)
        require(job, f"{key} не выполняется или срок истёк")
        require(job["ticket"] == ticket, f"{key} нужен действующий --ticket")
        if action == "renew":
            job["until"] = self.now + ttl
            print(f"{key} продлено на {ttl} с")
        else:
            del self.active[key]
            print(f"{key} освобождено. Статус результата задаёт бриф.")
        save(self.path, self.active)
